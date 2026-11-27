"""Token and PIN authentication manager with constant-time verification."""

from __future__ import annotations

import hmac
import os
import secrets

# Excludes visually ambiguous characters (0/O, 1/l/I) for clean QR URLs & manual entry.
TOKEN_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def generate_token(length: int = 6) -> str:
    """Generate a cryptographically secure random URL token."""
    return "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(length))


def generate_pin(digits: int = 4) -> str:
    """Generate a cryptographically secure zero-padded numeric PIN."""
    upper = 10**digits
    return f"{secrets.randbelow(upper):0{digits}d}"


def _constant_time_equals(candidate: str | None, expected: str) -> bool:
    if not isinstance(candidate, str) or not candidate:
        return False
    return hmac.compare_digest(candidate.strip().encode("utf-8"), expected.encode("utf-8"))


class AuthManager:
    """Manages session URL token and 4-digit PIN authentication."""

    def __init__(
        self,
        token: str | None = None,
        pin: str | None = None,
        *,
        require_auth: bool = True,
        use_env: bool = True,
    ) -> None:
        env_token = os.environ.get("LANZAPPER_TOKEN", "").strip() if use_env else ""
        env_pin = os.environ.get("LANZAPPER_PIN", "").strip() if use_env else ""

        self.token: str = (token.strip() if isinstance(token, str) and token.strip() else "") or env_token or generate_token()
        self.pin: str = (pin.strip() if isinstance(pin, str) and pin.strip() else "") or env_pin or generate_pin()
        self.require_auth: bool = bool(require_auth)

    def verify_token(self, candidate: str | None) -> bool:
        """Verify URL/header token using constant-time comparison."""
        if not self.require_auth:
            return True
        return _constant_time_equals(candidate, self.token)

    def verify_pin(self, candidate: str | None) -> bool:
        """Verify 4-digit PIN using constant-time comparison."""
        if not self.require_auth:
            return True
        return _constant_time_equals(candidate, self.pin)

    def verify_credentials(self, *, token: str | None = None, pin: str | None = None) -> bool:
        """Accept either a valid session token OR valid PIN (for /api/auth/verify)."""
        if not self.require_auth:
            return True
        token_ok = _constant_time_equals(token, self.token)
        pin_ok = _constant_time_equals(pin, self.pin)
        return token_ok or pin_ok

    def extract_token(
        self,
        *,
        query_token: str | None = None,
        header_token: str | None = None,
        authorization: str | None = None,
    ) -> str | None:
        """Extract token from X-LANzapper-Token header, Authorization Bearer, or ?token=."""
        if header_token and header_token.strip():
            return header_token.strip()
        if authorization and authorization.strip():
            parts = authorization.strip().split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
                return parts[1].strip()
        if query_token and query_token.strip():
            return query_token.strip()
        return None

    def regenerate(self) -> tuple[str, str]:
        """Rotate both token and PIN to fresh random values."""
        self.token = generate_token()
        self.pin = generate_pin()
        return self.token, self.pin
