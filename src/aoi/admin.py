"""Admin password for the Settings screen. One password, no user accounts.

Only a salted hash is stored (settings table). Forgotten: python -m aoi --reset-admin-password
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from .db import Store

KEY = "admin_password_hash"
MIN_LENGTH = 6
MAX_TRIES = 5            # wrong passwords in a row, then wait
WAIT_SEC = 30.0


def _hash(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 300_000).hex()


class Admin:
    def __init__(self, store: Store):
        self.store = store
        self._wrong = 0
        self._blocked_until = 0.0

    def is_set(self) -> bool:
        return bool(self.store.get_setting(KEY))

    def set_password(self, password: str) -> None:
        salt = os.urandom(16)
        self.store.set_setting(KEY, f"{salt.hex()}:{_hash(password, salt)}")

    def reset(self) -> None:
        self.store.set_setting(KEY, "")

    def wait_sec(self) -> float:
        """Seconds until the next try is allowed (0 = now)."""
        return max(0.0, self._blocked_until - time.monotonic())

    def check(self, password: str) -> bool:
        stored = self.store.get_setting(KEY) or ""
        if not stored or self.wait_sec() > 0:
            return False
        salt, digest = stored.split(":")
        if hmac.compare_digest(_hash(password, bytes.fromhex(salt)), digest):
            self._wrong = 0
            return True
        self._wrong += 1
        if self._wrong >= MAX_TRIES:
            self._wrong, self._blocked_until = 0, time.monotonic() + WAIT_SEC
        return False
