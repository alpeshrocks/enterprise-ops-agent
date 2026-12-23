"""Signed session tokens.

The demo lets anyone pick a user. In a real deployment `issue` would sit behind
the company's single sign-on; everything after it would stay the same.
"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time

LIFETIME = 8 * 3600


class Tokens:
    def __init__(self, secret: str | None = None) -> None:
        self._key = (secret or secrets.token_hex(32)).encode()

    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def issue(self, user: str, now: float | None = None) -> str:
        claims = {"user": user, "exp": (now or time.time()) + LIFETIME}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
        return f"{body}.{self._sign(body)}"

    def read(self, token: str, now: float | None = None) -> str | None:
        """The user id, or None when the token is forged, damaged or expired."""
        body, _, signature = token.partition(".")
        if not hmac.compare_digest(self._sign(body).encode(), signature.encode()):
            return None
        try:
            claims = json.loads(base64.urlsafe_b64decode(body))
        except (binascii.Error, ValueError):
            return None
        return str(claims["user"]) if claims["exp"] > (now or time.time()) else None
