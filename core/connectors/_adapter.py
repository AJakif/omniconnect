"""Shared plumbing for provider adapters: safe URL building and the raw passthrough."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, unquote, urlsplit

from core.capabilities.base import RawResponse
from core.errors import BadRequest
from core.session import ProviderSession

RAW_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


class ProviderAdapter:
    """Base for adapters. `api_base` is the provider API root, without trailing slash."""

    api_base: str

    def __init__(self, session: ProviderSession):
        self.session = session

    @property
    def _provider(self) -> str:
        return self.session.strategy.config.connector_id

    @staticmethod
    def seg(value: str) -> str:
        """Encode an ID as one URL path segment so it can never alter the path."""
        if not value or not isinstance(value, str) or value in (".", ".."):
            raise BadRequest("Invalid identifier.")
        return quote(value, safe="")

    def _same_origin(self, url: str) -> bool:
        base, target = urlsplit(self.api_base), urlsplit(url)
        return (target.scheme, target.netloc) == (base.scheme, base.netloc) and target.path.startswith(base.path)

    def check_page_token_url(self, token: str) -> str:
        """Providers that paginate with full URLs: only follow ones on the API origin,
        otherwise a forged token could make us send the bearer token elsewhere."""
        if not self._same_origin(token):
            raise BadRequest("Invalid page token.", provider=self._provider)
        return token

    def raw(self, method: str, path: str, *, params: dict | None = None, json: Any = None) -> RawResponse:
        method = method.upper()
        if method not in RAW_METHODS:
            raise BadRequest(f"Unsupported method {method!r}.")
        parts = urlsplit(path)
        decoded = unquote(unquote(parts.path))  # catch %2e%2e and double-encoded traversal
        if (
            parts.scheme
            or parts.netloc
            or path.startswith("//")
            or "\\" in decoded
            or any(ord(c) < 32 or ord(c) == 127 for c in path)
            or any(seg == ".." for seg in decoded.split("/"))
        ):
            raise BadRequest("raw() takes a path relative to the provider API root, not a full URL.")
        url = f"{self.api_base}/{path.lstrip('/')}"
        resp = self.session.request(method, url, params=params, json=json, raise_for_status=False)
        try:
            body = resp.json()
        except ValueError:
            body = None
        return RawResponse(
            status_code=resp.status_code,
            json=body,
            text=None if body is not None else resp.text,
            headers={k: v for k, v in resp.headers.items() if k.lower() in {"content-type", "retry-after", "etag"}},
        )
