"""OmniConnect client: a thin wrapper over the REST API (no provider logic here)."""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .errors import ConnectionFailed, OmniConnectError, from_response
from .models import FileContent, FileInfo, MailMessage, MailSummary, Page, RawResponse, parse


class OmniConnect:
    def __init__(self, base_url: str, api_key: str, *, http: Optional[httpx.Client] = None, timeout: float = 30.0,
                 tenant: Optional[str] = None):
        if not api_key:
            raise ValueError("api_key is required")
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self._http = http or httpx.Client(timeout=timeout)
        self._tenant = tenant

    def __repr__(self) -> str:  # never print the key
        return f"OmniConnect(base_url={self.base_url!r})"

    # ---- transport -----------------------------------------------------
    def _call(self, method: str, path: str, *, params: Optional[dict] = None, json: Any = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if self._tenant:
            params.setdefault("tenant", self._tenant)
        try:
            resp = self._http.request(
                method, self.base_url + path, params=params or None, json=json,
                headers={"Authorization": f"Bearer {self._key}"},
            )
        except httpx.HTTPError as exc:
            raise ConnectionFailed(f"Could not reach OmniConnect at {self.base_url}.", code="connection_error") from exc
        try:
            body = resp.json()
        except ValueError:
            body = None
        if resp.status_code >= 400:
            raise from_response(resp.status_code, body)
        return body

    # ---- connect lifecycle ---------------------------------------------
    def connect_session(self, provider: str, end_user: str) -> dict:
        """Create a single-use connect session: {"connect_url", "session_token", "expires_in"}.
        Safe to hand `connect_url` to a browser or the widget; it never contains your API key."""
        body = {"end_user": end_user}
        if self._tenant:
            body["tenant"] = self._tenant
        return self._call("POST", f"/v1/connect/{provider}", json=body)

    def connect_url(self, provider: str, end_user: str) -> str:
        """URL to send the end user's browser to so they can authorize `provider` (valid 10 min, single use)."""
        return self.connect_session(provider, end_user)["connect_url"]

    def is_connected(self, provider: str, end_user: str) -> bool:
        return bool(self._call("GET", f"/v1/connections/{provider}", params={"end_user": end_user})["connected"])

    def disconnect(self, provider: str, end_user: str) -> bool:
        """Revoke the end user's access. Returns False if they weren't connected."""
        return bool(self._call("DELETE", f"/v1/connections/{provider}", params={"end_user": end_user})["revoked"])

    # ---- capabilities --------------------------------------------------
    def files(self, provider: str, end_user: str) -> "Files":
        return Files(self, provider, end_user)

    def mail(self, provider: str, end_user: str) -> "Mail":
        return Mail(self, provider, end_user)


class _Capability:
    capability = ""

    def __init__(self, client: OmniConnect, provider: str, end_user: str):
        self._c, self.provider, self.end_user = client, provider, end_user

    def raw(self, method: str, path: str, *, params: Optional[dict] = None, json: Any = None) -> RawResponse:
        """Escape hatch: call the provider's own API (path relative to its API root)."""
        body = {"end_user": self.end_user, "capability": self.capability, "method": method, "path": path,
                "params": params, "json": json}
        return parse(RawResponse, self._c._call("POST", f"/v1/{self.provider}/raw", json=body))


class Files(_Capability):
    capability = "files"

    def list(self, folder_id: Optional[str] = None, *, page_size: int = 50, page_token: Optional[str] = None) -> Page[FileInfo]:
        d = self._c._call("GET", f"/v1/{self.provider}/files", params={
            "end_user": self.end_user, "folder_id": folder_id, "page_size": page_size, "page_token": page_token})
        return Page([parse(FileInfo, i) for i in d["items"]], d.get("next_page_token"))

    def read(self, file_id: str) -> FileContent:
        from urllib.parse import quote

        d = self._c._call("GET", f"/v1/{self.provider}/files/{quote(file_id, safe='')}", params={"end_user": self.end_user})
        return FileContent.from_json(d)


class Mail(_Capability):
    capability = "mail"

    def search(self, query: str = "", *, limit: int = 20, page_token: Optional[str] = None) -> Page[MailSummary]:
        d = self._c._call("GET", f"/v1/{self.provider}/messages", params={
            "end_user": self.end_user, "q": query, "limit": limit, "page_token": page_token})
        return Page([parse(MailSummary, i) for i in d["items"]], d.get("next_page_token"))

    def read(self, message_id: str) -> MailMessage:
        from urllib.parse import quote

        d = self._c._call("GET", f"/v1/{self.provider}/messages/{quote(message_id, safe='')}",
                          params={"end_user": self.end_user})
        return parse(MailMessage, d)


__all__ = ["OmniConnect", "OmniConnectError"]
