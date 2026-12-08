"""Decrypts credential envelopes sent by the frontend.

The browser encrypts sensitive fields (username/password) with a fresh AES-256-GCM key and
wraps that key with this server's RSA-OAEP (SHA-256) public key, so credentials never travel
as plain text in URLs or request bodies. Each payload carries a timestamp and a nonce that are
checked here to reject replays of a captured request.
"""

import base64
import json
import os
import threading
import time
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException
from pydantic import BaseModel

IS_PRODUCTION = os.environ.get("APP_ENV", "").lower() == "production"
MAX_CLOCK_SKEW_MS = 120_000
_KEY_PATH = Path(os.environ.get("RSA_PRIVATE_KEY_PATH", Path(__file__).parent / "keys" / "login_private.pem"))


class EncryptedEnvelope(BaseModel):
    k: str   # base64 RSA-OAEP-wrapped AES key
    iv: str  # base64 12-byte AES-GCM nonce
    d: str   # base64 AES-GCM ciphertext (+ tag) of the JSON payload


def _load_private_key():
    if _KEY_PATH.exists():
        return serialization.load_pem_private_key(_KEY_PATH.read_bytes(), password=None)
    if IS_PRODUCTION:
        raise RuntimeError(f"RSA private key not found at {_KEY_PATH}; set RSA_PRIVATE_KEY_PATH")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    _KEY_PATH.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    return key


_private_key = _load_private_key()
_public_pem = _private_key.public_key().public_bytes(
    serialization.Encoding.PEM,
    serialization.PublicFormat.SubjectPublicKeyInfo,
).decode()

_seen_nonces: dict[str, float] = {}
_nonce_lock = threading.Lock()


def public_key_pem() -> str:
    return _public_pem


def _consume_nonce(nonce: str) -> bool:
    now = time.time()
    with _nonce_lock:
        for stale in [n for n, exp in _seen_nonces.items() if exp < now]:
            del _seen_nonces[stale]
        if nonce in _seen_nonces:
            return False
        _seen_nonces[nonce] = now + (2 * MAX_CLOCK_SKEW_MS) / 1000
        return True


def decrypt_envelope(envelope: EncryptedEnvelope) -> dict:
    invalid = HTTPException(status_code=400, detail="Invalid encrypted payload")
    try:
        aes_key = _private_key.decrypt(
            base64.b64decode(envelope.k),
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        plaintext = AESGCM(aes_key).decrypt(base64.b64decode(envelope.iv), base64.b64decode(envelope.d), None)
        payload = json.loads(plaintext)
    except Exception:
        raise invalid
    if not isinstance(payload, dict):
        raise invalid
    ts, nonce = payload.pop("ts", None), payload.pop("nonce", None)
    if not isinstance(ts, (int, float)) or not isinstance(nonce, str) or not nonce:
        raise invalid
    if abs(time.time() * 1000 - ts) > MAX_CLOCK_SKEW_MS:
        raise invalid
    if not _consume_nonce(nonce):
        raise invalid
    return payload
