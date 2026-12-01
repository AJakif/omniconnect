"""OAuth2 authorization-code strategy with PKCE (shared by Google and Microsoft).

Connect: `start_connect()` returns the provider URL; after the redirect back,
`complete_connect(state, code)` exchanges the code and stores tokens in the vault.
Use: `get_valid_token()` transparently refreshes an expired token, so callers
never see a raw 401. `revoke()` invalidates the provider grant and deletes the
stored token.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

from core.errors import AuthError, NotConnected, ReconnectRequired
from core.vault import DEFAULT_TENANT, TokenCorrupted, TokenNotFound, TokenRecord, TokenVault

__all__ = ["AuthError", "OAuth2Config", "OAuth2Strategy", "STATE_TTL_SECONDS"]

STATE_TTL_SECONDS = 600
_NS = "oauth_state"


@dataclass(frozen=True)
class OAuth2Config:
    connector_id: str
    client_id: str
    client_secret: str
    authorize_url: str
    token_url: str
    redirect_uri: str
    scopes: list[str]
    revoke_url: str | None = None
    display_name: str | None = None
    extra_authorize_params: dict[str, str] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.display_name or self.connector_id.title()


class OAuth2Strategy:
    def __init__(self, config: OAuth2Config, vault: TokenVault, http: httpx.Client | None = None):
        self.config = config
        self.vault = vault
        self.http = http or httpx.Client(timeout=15)
        self._refresh_lock = threading.Lock()

    # ---- connect -------------------------------------------------------
    def start_connect(self, end_user: str, tenant: str = DEFAULT_TENANT, binding: str | None = None) -> str:
        """`binding` ties the flow to one browser (a cookie nonce): without it, an attacker could
        start a flow for their own end_user and trick a victim into approving it."""
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.vault.one_time.put(
            _NS,
            state,
            {"c": self.config.connector_id, "t": tenant, "u": end_user, "v": verifier, "b": binding},
            STATE_TTL_SECONDS,
        )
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

    def complete_connect(self, state: str, code: str, binding: str | None = None) -> TokenRecord:
        pending = self.vault.one_time.pop(_NS, state)  # single use
        if pending is None or pending["c"] != self.config.connector_id:
            raise AuthError(
                "Connect session is invalid or expired; restart the connect flow.", provider=self.config.connector_id
            )
        if pending.get("b") and not hmac.compare_digest(str(pending["b"]), binding or ""):
            raise AuthError(
                "Connect session does not belong to this browser; restart the connect flow.",
                provider=self.config.connector_id,
            )
        data = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.config.redirect_uri,
                "code_verifier": pending["v"],
            }
        )
        token = self._to_record(data, previous=None)
        self.vault.put(pending["u"], self.config.connector_id, token, tenant=pending["t"])
        return token

    # ---- use -----------------------------------------------------------
    def get_valid_token(self, end_user: str, tenant: str = DEFAULT_TENANT) -> TokenRecord:
        token = self._load(end_user, tenant)
        if token.is_expired():
            token = self.refresh(end_user, tenant)
        return token

    def refresh(self, end_user: str, tenant: str = DEFAULT_TENANT, *, stale: str | None = None) -> TokenRecord:
        """Refresh the stored token. `stale` is the access token the caller saw fail:
        if another thread already replaced it, reuse that instead of refreshing again."""
        with self._refresh_lock:
            current = self._load(end_user, tenant)
            if stale is not None and current.access_token != stale:
                return current
            if stale is None and not current.is_expired():
                return current
            label = self.config.label
            if not current.refresh_token:
                self.vault.delete(end_user, self.config.connector_id, tenant)
                raise ReconnectRequired(
                    f"{label} token expired and cannot be refreshed, user must reconnect.",
                    provider=self.config.connector_id,
                )
            try:
                data = self._token_request({"grant_type": "refresh_token", "refresh_token": current.refresh_token})
            except AuthError as exc:
                if exc.provider_error in ("invalid_grant", "invalid_token", "unauthorized_client", "interaction_required"):
                    # Grant revoked/expired at the provider: stored token is useless.
                    self.vault.delete(end_user, self.config.connector_id, tenant)
                    raise ReconnectRequired(
                        f"{label} token expired or was revoked, user must reconnect.",
                        provider=self.config.connector_id,
                    ) from exc
                raise
            fresh = self._to_record(data, previous=current)
            self.vault.put(end_user, self.config.connector_id, fresh, tenant=tenant)
            return fresh

    def revoke(self, end_user: str, tenant: str = DEFAULT_TENANT) -> bool:
        """Revoke access: ask the provider to invalidate the grant (best effort), then
        always delete the local token. Returns True if a connection existed."""
        try:
            token = self.vault.get(end_user, self.config.connector_id, tenant)
        except TokenNotFound:
            return False
        except TokenCorrupted:
            self.vault.delete(end_user, self.config.connector_id, tenant)
            return True
        if self.config.revoke_url:
            try:
                self.http.post(self.config.revoke_url, data={"token": token.refresh_token or token.access_token})
            except httpx.HTTPError:
                pass  # local deletion below still cuts our access
        self.vault.delete(end_user, self.config.connector_id, tenant)
        return True

    # ---- internals -----------------------------------------------------
    def _load(self, end_user: str, tenant: str) -> TokenRecord:
        label, cid = self.config.label, self.config.connector_id
        try:
            return self.vault.get(end_user, cid, tenant)
        except TokenNotFound as exc:
            raise NotConnected(f"No {label} connection for this user, user must connect.", provider=cid) from exc
        except TokenCorrupted as exc:
            raise ReconnectRequired(f"Stored {label} credentials are unreadable, user must reconnect.", provider=cid) from exc

    def _token_request(self, form: dict[str, str]) -> dict:
        cid = self.config.connector_id
        form = {**form, "client_id": self.config.client_id, "client_secret": self.config.client_secret}
        try:
            resp = self.http.post(self.config.token_url, data=form)
        except httpx.HTTPError as exc:
            raise AuthError(f"Could not reach the {self.config.label} token endpoint.", provider=cid) from exc
        if resp.status_code != 200:
            # Report the provider's error code only; never echo secrets or full bodies.
            try:
                code = str(resp.json().get("error", "unknown_error"))[:64]
            except (ValueError, AttributeError):
                code = "unknown_error"
            raise AuthError(
                f"{self.config.label} rejected the token request ({code}).", provider=cid, provider_error=code
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise AuthError(f"{self.config.label} returned an invalid token response.", provider=cid) from exc

    def _to_record(self, data: dict, previous: TokenRecord | None) -> TokenRecord:
        if "access_token" not in data:
            raise AuthError(f"{self.config.label} token response had no access_token.", provider=self.config.connector_id)
        expires_in = data.get("expires_in")
        return TokenRecord(
            access_token=data["access_token"],
            # Providers usually omit refresh_token on refresh; keep the old one.
            refresh_token=data.get("refresh_token") or (previous.refresh_token if previous else None),
            expires_at=time.time() + float(expires_in) if expires_in else None,
            scopes=data["scope"].split() if data.get("scope") else list(self.config.scopes),
            token_type=data.get("token_type", "Bearer"),
        )
