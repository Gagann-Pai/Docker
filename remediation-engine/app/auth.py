"""Authentication, HMAC session tokens, and login rate-limiting for the portal API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import defaultdict
from typing import Callable

SESSION_COOKIE_NAME = "portal_session"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode((raw + padding).encode("ascii"))


class AuthManager:
    """Verifies portal credentials, issues signed session cookies, and rate-limits logins."""

    def __init__(
        self,
        admin_user: str,
        admin_password: str,
        session_secret: str,
        session_ttl_seconds: int = 43200,
        rate_limit_attempts: int = 5,
        rate_limit_window_seconds: int = 60,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self._admin_user = admin_user
        self._pw_salt = secrets.token_bytes(16)
        self._pw_hash = self._hash_password(admin_password, self._pw_salt)
        self._secret_bytes = session_secret.encode("utf-8")
        self._session_ttl = session_ttl_seconds
        self._rate_limit_attempts = rate_limit_attempts
        self._rate_limit_window = rate_limit_window_seconds
        self._time_fn = time_fn
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = defaultdict(list)

    @staticmethod
    def _hash_password(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)

    def check_rate_limit(self, client_key: str) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds) for ``client_key``."""
        with self._lock:
            now = self._time_fn()
            cutoff = now - self._rate_limit_window
            recent = [ts for ts in self._failures.get(client_key, []) if ts >= cutoff]
            self._failures[client_key] = recent
            if len(recent) >= self._rate_limit_attempts:
                retry_after = max(1.0, self._rate_limit_window - (now - recent[0]))
                return False, retry_after
            return True, 0.0

    def record_failure(self, client_key: str) -> None:
        """Record a failed login attempt for rate-limiting."""
        with self._lock:
            now = self._time_fn()
            cutoff = now - self._rate_limit_window
            recent = [ts for ts in self._failures.get(client_key, []) if ts >= cutoff]
            recent.append(now)
            self._failures[client_key] = recent

    def reset_failures(self, client_key: str) -> None:
        """Clear rate-limit history after a successful login."""
        with self._lock:
            self._failures.pop(client_key, None)

    def verify_credentials(self, username: str, password: str) -> bool:
        """Verify username and password using constant-time comparisons."""
        user_ok = hmac.compare_digest(
            hashlib.sha256(username.encode("utf-8")).digest(),
            hashlib.sha256(self._admin_user.encode("utf-8")).digest(),
        )
        candidate_hash = self._hash_password(password, self._pw_salt)
        pw_ok = hmac.compare_digest(candidate_hash, self._pw_hash)
        return user_ok and pw_ok

    def create_session_token(self, username: str) -> str:
        """Create an HMAC-SHA256 signed session token."""
        now = int(self._time_fn())
        payload = {
            "sub": username,
            "iat": now,
            "exp": now + self._session_ttl,
            "jti": secrets.token_hex(8),
        }
        body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = _b64url_encode(
            hmac.new(self._secret_bytes, body.encode("ascii"), hashlib.sha256).digest()
        )
        return f"{body}.{sig}"

    def verify_session_token(self, token: str | None) -> str | None:
        """Return the authenticated username if ``token`` is valid and unexpired."""
        if not token or "." not in token:
            return None
        try:
            body, sig = token.split(".", 1)
            expected_sig = _b64url_encode(
                hmac.new(self._secret_bytes, body.encode("ascii"), hashlib.sha256).digest()
            )
            if not hmac.compare_digest(sig, expected_sig):
                return None
            payload = json.loads(_b64url_decode(body).decode("utf-8"))
            if not isinstance(payload, dict):
                return None
            exp = int(payload.get("exp", 0))
            if exp <= int(self._time_fn()):
                return None
            sub = payload.get("sub")
            return str(sub) if sub else None
        except (ValueError, TypeError, json.JSONDecodeError):
            return None
