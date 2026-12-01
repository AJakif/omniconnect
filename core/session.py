"""Authenticated, retrying HTTP session for one (tenant, end_user, connector).

Capability adapters talk to providers only through this. It adds the bearer
token, refreshes once on a 401, retries 429/5xx with capped backoff (honouring
Retry-After), and converts provider failures into the unified error contract.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx

from core.auth.oauth2 import OAuth2Strategy
from core.errors import BadRequest, Forbidden, NotFound, ProviderError, RateLimited, ReconnectRequired
from core.vault import DEFAULT_TENANT

RETRY_STATUSES = {429, 500, 502, 503, 504}
IDEMPOTENT = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}


class ProviderSession:
    def __init__(
        self,
        strategy: OAuth2Strategy,
        end_user: str,
        tenant: str = DEFAULT_TENANT,
        *,
        max_retries: int = 3,
        max_wait: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.strategy = strategy
        self.end_user = end_user
        self.tenant = tenant
        self.max_retries = max_retries
        self.max_wait = max_wait
        self._sleep = sleep

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json: object = None,
        headers: dict | None = None,
        raise_for_status: bool = True,
    ) -> httpx.Response:
        cfg = self.strategy.config
        method = method.upper()
        token = self.strategy.get_valid_token(self.end_user, self.tenant)
        refreshed = False
        attempt = 0
        while True:
            try:
                resp = self.strategy.http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={**(headers or {}), "Authorization": f"{token.token_type} {token.access_token}"},
                    follow_redirects=True,  # httpx drops Authorization on cross-origin redirects
                )
            except httpx.TransportError as exc:
                if method in IDEMPOTENT and attempt < self.max_retries:
                    self._sleep(self._backoff(attempt, None))
                    attempt += 1
                    continue
                raise ProviderError(f"Could not reach {cfg.label}.", provider=cfg.connector_id) from exc

            if resp.status_code == 401:
                if refreshed:
                    raise ReconnectRequired(
                        f"{cfg.label} rejected the credentials, user must reconnect.", provider=cfg.connector_id
                    )
                token = self.strategy.refresh(self.end_user, self.tenant, stale=token.access_token)
                refreshed = True
                continue

            if resp.status_code in RETRY_STATUSES and attempt < self.max_retries:
                if resp.status_code == 429 or method in IDEMPOTENT:
                    wait = self._retry_after(resp)
                    if wait is None or wait <= self.max_wait:
                        self._sleep(self._backoff(attempt, wait))
                        attempt += 1
                        continue
            break

        if raise_for_status:
            self._raise_for_status(resp)
        return resp

    # ---- helpers -------------------------------------------------------
    @staticmethod
    def _retry_after(resp: httpx.Response) -> float | None:
        raw = resp.headers.get("retry-after")
        try:
            return max(0.0, float(raw)) if raw is not None else None
        except ValueError:
            return None

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, self.max_wait)
        return min(0.5 * (2**attempt), self.max_wait)

    def _raise_for_status(self, resp: httpx.Response) -> None:
        s = resp.status_code
        if s < 400:
            return
        cfg = self.strategy.config
        p = cfg.connector_id
        if s == 403:
            raise Forbidden(
                f"{cfg.label} denied access; the connected account may lack the required permission or scope.",
                provider=p,
            )
        if s == 404:
            raise NotFound(f"{cfg.label} could not find the requested item.", provider=p)
        if s == 429:
            raise RateLimited(
                f"{cfg.label} rate limit reached, retry later.", provider=p, retry_after=self._retry_after(resp)
            )
        if s >= 500:
            raise ProviderError(f"{cfg.label} is unavailable (HTTP {s}).", provider=p)
        raise BadRequest(f"{cfg.label} rejected the request (HTTP {s}).", provider=p)
