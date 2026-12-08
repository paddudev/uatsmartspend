"""Serves the API under opaque alias paths (/api/<code>/...) instead of real route names.

The alias map lives in api_aliases.json (shared with the frontend). Requests to /api/<code><rest>
are rewritten to <real prefix><rest> before routing. In production (APP_ENV=production), any
request that does not come through an alias is answered with 404, so real paths stay hidden.
"""

import json
from pathlib import Path

from starlette.responses import JSONResponse

ALIAS_FILE = Path(__file__).parent / "api_aliases.json"
ALIAS_ROOT = "/api/"
PUBLIC_PATHS = {"/"}


def load_aliases() -> dict[str, str]:
    """Returns code -> real path prefix."""
    prefixes = json.loads(ALIAS_FILE.read_text())
    return {code: prefix for prefix, code in prefixes.items()}


class AliasMiddleware:
    def __init__(self, app, block_real_paths: bool):
        self.app = app
        self.block_real_paths = block_real_paths
        self.code_to_prefix = load_aliases()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope["path"]
        if path.startswith(ALIAS_ROOT):
            code, sep, rest = path[len(ALIAS_ROOT):].partition("/")
            prefix = self.code_to_prefix.get(code)
            if prefix is None:
                return await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            real_path = prefix + (sep + rest if sep else "")
            scope = dict(scope, path=real_path, raw_path=real_path.encode())
        elif self.block_real_paths and path not in PUBLIC_PATHS:
            return await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)

        return await self.app(scope, receive, send)
