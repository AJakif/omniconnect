"""Single-use, expiring server-side records (OAuth state, connect sessions).

Stored in the same SQLite file as the vault so several workers/containers share
them. Keys are hashed and payloads are encrypted, so a DB read reveals neither
the state value nor the PKCE verifier.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time

from cryptography.fernet import Fernet, InvalidToken


class OneTimeStore:
    def __init__(self, db_path: str, fernet: Fernet):
        self._fernet = fernet
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS one_time (
                   namespace TEXT NOT NULL,
                   key_hash TEXT NOT NULL,
                   payload BLOB NOT NULL,
                   expires_at REAL NOT NULL,
                   PRIMARY KEY (namespace, key_hash)
               )"""
        )
        self._db.commit()

    @staticmethod
    def _hash(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    def put(self, namespace: str, key: str, payload: dict, ttl: float) -> None:
        now = time.time()
        blob = self._fernet.encrypt(json.dumps(payload).encode())
        with self._lock:
            self._db.execute("DELETE FROM one_time WHERE expires_at < ?", (now,))
            self._db.execute(
                "INSERT OR REPLACE INTO one_time VALUES (?, ?, ?, ?)",
                (namespace, self._hash(key), blob, now + ttl),
            )
            self._db.commit()

    def pop(self, namespace: str, key: str) -> dict | None:
        """Atomically consume a record. Returns None if missing, used or expired."""
        with self._lock:
            row = self._db.execute(
                "SELECT payload, expires_at FROM one_time WHERE namespace=? AND key_hash=?",
                (namespace, self._hash(key)),
            ).fetchone()
            if row is None:
                return None
            self._db.execute(
                "DELETE FROM one_time WHERE namespace=? AND key_hash=?", (namespace, self._hash(key))
            )
            self._db.commit()
        if row[1] < time.time():
            return None
        try:
            return json.loads(self._fernet.decrypt(bytes(row[0])))
        except (InvalidToken, ValueError):
            return None
