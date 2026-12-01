"""Encrypted token vault.

Tokens are stored as Fernet (AES-128-CBC + HMAC-SHA256) ciphertext in SQLite,
keyed by (tenant, end_user, connector_id). The encryption key comes from the
environment (OMNICONNECT_ENCRYPTION_KEY), never from connector code.

Fernet is authenticated, so a tampered row fails to decrypt. The row's identity
is also embedded inside the encrypted payload and re-checked on read, so a
ciphertext copied onto another user's row is rejected too.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from core.state import OneTimeStore

DEFAULT_TENANT = "default"
KEY_ENV = "OMNICONNECT_ENCRYPTION_KEY"


class VaultError(Exception):
    """Base class for vault failures."""


class TokenNotFound(VaultError):
    """No token stored for this (tenant, end_user, connector)."""


class TokenCorrupted(VaultError):
    """Stored token failed authentication or does not belong to this row."""


@dataclass
class TokenRecord:
    access_token: str
    refresh_token: str | None = None
    expires_at: float | None = None  # unix seconds; None = non-expiring
    scopes: list[str] = field(default_factory=list)
    token_type: str = "Bearer"

    def is_expired(self, skew: float = 60.0) -> bool:
        return self.expires_at is not None and time.time() >= self.expires_at - skew


def generate_key() -> str:
    return Fernet.generate_key().decode()


class TokenVault:
    def __init__(self, db_path: str = ":memory:", key: str | bytes | None = None):
        key = key or os.environ.get(KEY_ENV)
        if not key:
            raise VaultError(
                f"No encryption key. Set {KEY_ENV} (generate one with "
                "`python -c \"from core.vault import generate_key; print(generate_key())\"`)."
            )
        # Comma-separated keys enable rotation: the first encrypts, all of them can decrypt.
        raw = key.decode() if isinstance(key, bytes) else key
        try:
            self._fernet = MultiFernet([Fernet(k.strip()) for k in raw.split(",") if k.strip()])
        except (ValueError, TypeError):
            raise VaultError(f"{KEY_ENV} is not a valid Fernet key (32 url-safe base64 bytes).") from None
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        if db_path != ":memory:":
            try:
                os.chmod(db_path, 0o600)  # tokens are encrypted, but keep the file private anyway
            except OSError:
                pass
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS tokens (
                   tenant TEXT NOT NULL,
                   end_user TEXT NOT NULL,
                   connector_id TEXT NOT NULL,
                   ciphertext BLOB NOT NULL,
                   updated_at REAL NOT NULL,
                   PRIMARY KEY (tenant, end_user, connector_id)
               )"""
        )
        self._db.commit()
        # Shared single-use records (OAuth state, connect sessions) live in the same file.
        self.one_time = OneTimeStore(db_path, self._fernet)

    def exists(self, end_user: str, connector_id: str, tenant: str = DEFAULT_TENANT) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM tokens WHERE tenant=? AND end_user=? AND connector_id=?",
                (tenant, end_user, connector_id),
            ).fetchone() is not None

    def put(self, end_user: str, connector_id: str, token: TokenRecord, tenant: str = DEFAULT_TENANT) -> None:
        payload = json.dumps(
            {"tenant": tenant, "end_user": end_user, "connector_id": connector_id, "token": asdict(token)}
        ).encode()
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO tokens VALUES (?, ?, ?, ?, ?)",
                (tenant, end_user, connector_id, self._fernet.encrypt(payload), time.time()),
            )
            self._db.commit()

    def get(self, end_user: str, connector_id: str, tenant: str = DEFAULT_TENANT) -> TokenRecord:
        with self._lock:
            row = self._db.execute(
                "SELECT ciphertext FROM tokens WHERE tenant=? AND end_user=? AND connector_id=?",
                (tenant, end_user, connector_id),
            ).fetchone()
        if row is None:
            raise TokenNotFound(f"No {connector_id} connection for user {end_user!r}; user must connect.")
        try:
            data = json.loads(self._fernet.decrypt(bytes(row[0])))
        except (InvalidToken, ValueError) as exc:
            raise TokenCorrupted(f"Stored {connector_id} token is unreadable; user must reconnect.") from exc
        if (data["tenant"], data["end_user"], data["connector_id"]) != (tenant, end_user, connector_id):
            raise TokenCorrupted(f"Stored {connector_id} token does not match its owner; user must reconnect.")
        return TokenRecord(**data["token"])

    def delete(self, end_user: str, connector_id: str, tenant: str = DEFAULT_TENANT) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM tokens WHERE tenant=? AND end_user=? AND connector_id=?",
                (tenant, end_user, connector_id),
            )
            self._db.commit()
        return cur.rowcount > 0

    def close(self) -> None:
        self._db.close()
