import apiClient from "./client";

// Encrypts sensitive fields (credentials) before they leave the browser.
// A fresh AES-256-GCM key encrypts the JSON payload; that key is wrapped with the backend's
// RSA-OAEP (SHA-256) public key. The backend rejects stale timestamps and reused nonces,
// so a captured request cannot be replayed.

let publicKeyPromise = null;

function pemToArrayBuffer(pem) {
  const base64 = pem.replace(/-----(BEGIN|END) PUBLIC KEY-----/g, "").replace(/\s+/g, "");
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return bytes.buffer;
}

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary);
}

function getPublicKey() {
  if (!publicKeyPromise) {
    publicKeyPromise = apiClient
      .get("/auth/key")
      .then((res) =>
        crypto.subtle.importKey(
          "spki",
          pemToArrayBuffer(res.data.public_key),
          { name: "RSA-OAEP", hash: "SHA-256" },
          false,
          ["encrypt"],
        ),
      )
      .catch((err) => {
        publicKeyPromise = null; // allow a retry on the next call
        throw err;
      });
  }
  return publicKeyPromise;
}

export async function encryptPayload(fields) {
  const publicKey = await getPublicKey();
  const aesKey = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const plaintext = new TextEncoder().encode(
    JSON.stringify({ ...fields, ts: Date.now(), nonce: crypto.randomUUID() }),
  );
  const ciphertext = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, aesKey, plaintext);
  const rawKey = await crypto.subtle.exportKey("raw", aesKey);
  const wrappedKey = await crypto.subtle.encrypt({ name: "RSA-OAEP" }, publicKey, rawKey);
  return { k: toBase64(wrappedKey), iv: toBase64(iv), d: toBase64(ciphertext) };
}
