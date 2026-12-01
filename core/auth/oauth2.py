"""OAuth2 authorization-code strategy with PKCE (shared by Google and Microsoft).

Flow: `start_connect()` returns the provider URL to send the user to; after the
redirect back, `complete_connect(state, code)` exchanges the code and stores the
tokens in the vault. State is single-use and expires.

State is held in-process for now; the REST slice must move it to shared storage
before running more than one worker.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

from core.vault import DEFAULT_TENANT, TokenRecord, TokenVault

STATE_TTL_SECONDS = 600


class AuthError(Exception):
    """Connect/refresh failure with a message safe to show a developer."""


@dataclass(frozen=True)
class OAuth2Config:
    connector_id: str
    client_id: str
    client_secret: str
    authorize_url: str
    token_url: str
    redirect_uri: str
    scopes: list[str]
    extra_authorize_params: dict[str, str] = field(default_factory=dict)


@dataclass
class _PendingState:
    tenant: str
    end_user: str
    code_verifier: str
    expires_at: float


class OAuth2Strategy:
    def __init__(self, config: OAuth2Config, vault: TokenVault, http: httpx.Client | None = None):
        self.config = config
        self.vault = vault
        self._http = http or httpx.Client(timeout=15)
        self._pending: dict[str, _PendingState] = {}
        self._lock = threading.Lock()

    def start_connect(self, end_user: str, tenant: str = DEFAULT_TENANT) -> str:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        with self._lock:
            now = time.time()
            self._pending = {k: v for k, v in self._pending.items() if v.expires_at > now}
            self._pending[state] = _PendingState(tenant, end_user, verifier, now + STATE_TTL_SECONDS)
        params = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": " ".join(self.config.scopes),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **self.config.extra_authorize_params,
        }
        return f"{self.config.authorize_url}?{urlencode(params)}"

    def complete_connect(self, state: str, code: str) -> TokenRecord:
        with self._lock:
            pending = self._pending.pop(state, None)  # single use
        if pending is None or pending.expires_at < time.time():
            raise AuthError("Connect session is invalid or expired; restart the connect flow.")
        data = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.config.redirect_uri,
                "code_verifier": pending.code_verifier,
            }
        )
        token = self._to_record(data, previous=None)
        self.vault.put(pending.end_user, self.config.connector_id, token, tenant=pending.tenant)
        return token

    def _token_request(self, form: dict[str, str]) -> dict:
        form = {**form, "client_id": self.config.client_id, "client_secret": self.config.client_secret}
        try:
            resp = self._http.post(self.config.token_url, data=form)
        except httpx.HTTPError as exc:
            raise AuthError(f"Could not reach {self.config.connector_id} token endpoint.") from exc
        if resp.status_code != 200:
            # Report the provider's error code only; never echo secrets or full bodies.
            try:
                code = resp.json().get("error", "unknown_error")
            except ValueError:
                code = "unknown_error"
            raise AuthError(f"{self.config.connector_id} rejected the token request ({code}).")
        return resp.json()

    def _to_record(self, data: dict, previous: TokenRecord | None) -> TokenRecord:
        if "access_token" not in data:
            raise AuthError(f"{self.config.connector_id} token response had no access_token.")
        expires_in = data.get("expires_in")
        return TokenRecord(
            access_token=data["access_token"],
            # Providers omit refresh_token on refresh; keep the old one.
            refresh_token=data.get("refresh_token") or (previous.refresh_token if previous else None),
            expires_at=time.time() + float(expires_in) if expires_in else None,
            scopes=data["scope"].split() if data.get("scope") else list(self.config.scopes),
            token_type=data.get("token_type", "Bearer"),
        )
