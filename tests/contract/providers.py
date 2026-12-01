"""Provider fixtures for the capability contract suite.

Each provider seeds the SAME logical data (see EXPECTED) behind a mocked
provider API in its own wire format. The contract tests then assert identical
unified results, proving the abstraction unifies the vendors.
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from core.auth.oauth2 import OAuth2Strategy
from core.connectors import get_connector
from core.session import ProviderSession
from core.vault import TokenRecord, TokenVault, generate_key

# ---- shared logical data ----------------------------------------------------
FILE_CONTENT = b"hello world"
MAILS = [  # newest first
    dict(id="m2", thread="t2", subject="Lunch plans", sender_name="Carol", sender="carol@acme.test",
         to=["bob@x.test"], cc=[], ts_ms=1709371800000, date="2024-03-02T09:30:00Z",
         text="Pizza at noon?", html="<p>Pizza at noon?</p>"),
    dict(id="m1", thread="t1", subject="Invoice March", sender_name="Billing", sender="billing@acme.test",
         to=["bob@x.test", "dan@x.test"], cc=["cfo@x.test"], ts_ms=1709287200000, date="2024-03-01T10:00:00Z",
         text="Please pay invoice 42", html="<p>Please pay invoice 42</p>"),
]


@dataclass
class Env:
    name: str
    files: Any
    mail: Any
    session: ProviderSession
    mock: Any
    vault: TokenVault
    strategy: OAuth2Strategy
    raw_path: str = ""  # a valid provider-relative path, for raw() tests


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


class BaseMock:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.canned: list[httpx.Response] = []  # consumed first, for error-path tests

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.canned:
            return self.canned.pop(0)
        if req.headers.get("authorization") != "Bearer good":
            return httpx.Response(401, json={"error": "invalid_token"})
        return self.route(req)

    def route(self, req: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise NotImplementedError


def build_env(name: str, mock: BaseMock, tmp_path, config_factory: Callable, raw_path: str) -> Env:
    vault = TokenVault(str(tmp_path / f"{name}.db"), key=generate_key())
    vault.put("alice", name, TokenRecord("good", "refresh", time.time() + 3600))
    http = httpx.Client(transport=httpx.MockTransport(mock))
    strategy = OAuth2Strategy(config_factory(), vault, http=http)
    session = ProviderSession(strategy, "alice", sleep=lambda s: None)
    connector = get_connector(name)
    return Env(name, connector.file_store(session), connector.mail_box(session), session, mock, vault, strategy, raw_path)


# ---- Google -----------------------------------------------------------------
class GoogleMock(BaseMock):
    FILES = {
        "f1": dict(id="f1", name="Docs", mimeType="application/vnd.google-apps.folder",
                   modifiedTime="2024-02-01T08:00:00.000Z", parents=["root"], webViewLink="https://drive.test/f1"),
        "file1": dict(id="file1", name="report.txt", mimeType="text/plain", size="11",
                      modifiedTime="2024-03-01T10:00:00.000Z", parents=["root"], webViewLink="https://drive.test/file1"),
        "notes": dict(id="notes", name="notes.md", mimeType="text/markdown", size="5",
                      modifiedTime="2024-03-03T10:00:00.000Z", parents=["f1"], webViewLink="https://drive.test/notes"),
        "big": dict(id="big", name="big.bin", mimeType="application/octet-stream", size=str(10**9),
                    modifiedTime="2024-03-03T10:00:00.000Z", parents=["root"]),
        "gdoc": dict(id="gdoc", name="Plan", mimeType="application/vnd.google-apps.document",
                     modifiedTime="2024-03-03T10:00:00.000Z", parents=["root"]),
    }
    CHILDREN = {"root": ["f1", "file1"], "f1": ["notes"]}
    BYTES = {"file1": FILE_CONTENT, "notes": b"# hi"}

    def route(self, req):
        path, q = req.url.path, dict(req.url.params)
        if path == "/drive/v3/files":
            m = re.search(r"'([^']+)' in parents", q["q"])
            ids = self.CHILDREN.get(m.group(1), [])
            start = int(q.get("pageToken", 0))
            size = int(q["pageSize"])
            page = ids[start : start + size]
            body = {"files": [self.FILES[i] for i in page]}
            if start + size < len(ids):
                body["nextPageToken"] = str(start + size)
            return httpx.Response(200, json=body)
        m = re.fullmatch(r"/drive/v3/files/([^/]+)(/export)?", req.url.raw_path.decode().split("?")[0])
        if m:
            fid = m.group(1)
            if fid not in self.FILES:
                return httpx.Response(404, json={"error": {"message": "File not found"}})
            if m.group(2):
                return httpx.Response(200, content=b"plan text", headers={"content-type": q["mimeType"]})
            if q.get("alt") == "media":
                return httpx.Response(200, content=self.BYTES[fid])
            return httpx.Response(200, json=self.FILES[fid])
        if path == "/gmail/v1/users/me/messages":
            term = q.get("q", "").lower()
            hits = [m for m in MAILS if term in (m["subject"] + m["text"]).lower()]
            start, size = int(q.get("pageToken", 0)), int(q["maxResults"])
            body: dict = {"resultSizeEstimate": len(hits)}
            if hits[start : start + size]:
                body["messages"] = [{"id": m["id"], "threadId": m["thread"]} for m in hits[start : start + size]]
            if start + size < len(hits):
                body["nextPageToken"] = str(start + size)
            return httpx.Response(200, json=body)
        m = re.fullmatch(r"/gmail/v1/users/me/messages/([^/]+)", path)
        if m:
            mail = next((x for x in MAILS if x["id"] == m.group(1)), None)
            if not mail:
                return httpx.Response(404, json={"error": {"message": "Not Found"}})
            headers = [
                {"name": "Subject", "value": mail["subject"]},
                {"name": "From", "value": f'{mail["sender_name"]} <{mail["sender"]}>'},
                {"name": "Date", "value": "ignored"},
            ]
            payload: dict = {"headers": headers}
            if q.get("format") == "full":
                headers += [{"name": "To", "value": ", ".join(mail["to"])}]
                if mail["cc"]:
                    headers.append({"name": "Cc", "value": ", ".join(mail["cc"])})
                payload.update(
                    mimeType="multipart/alternative",
                    parts=[
                        {"mimeType": "text/plain", "body": {"data": b64(mail["text"])}},
                        {"mimeType": "text/html", "body": {"data": b64(mail["html"])}},
                    ],
                )
            return httpx.Response(
                200,
                json=dict(id=mail["id"], threadId=mail["thread"], internalDate=str(mail["ts_ms"]),
                          snippet=mail["text"][:40], payload=payload),
            )
        return httpx.Response(404, json={})


def google_env(tmp_path) -> Env:
    from core.connectors.google import oauth2_config

    return build_env("google", GoogleMock(), tmp_path, lambda: oauth2_config("cid", "sec", "http://x/cb"), "files/file1")


# ---- Microsoft --------------------------------------------------------------
GRAPH = "https://graph.microsoft.com/v1.0"


class MicrosoftMock(BaseMock):
    FILES = {
        "f1": dict(id="f1", name="Docs", size=4096, folder={"childCount": 1}, lastModifiedDateTime="2024-02-01T08:00:00Z",
                   parentReference={"id": "root"}, webUrl="https://onedrive.test/f1"),
        "file1": dict(id="file1", name="report.txt", size=11, file={"mimeType": "text/plain"},
                      lastModifiedDateTime="2024-03-01T10:00:00Z", parentReference={"id": "root"},
                      webUrl="https://onedrive.test/file1"),
        "notes": dict(id="notes", name="notes.md", size=5, file={"mimeType": "text/markdown"},
                      lastModifiedDateTime="2024-03-03T10:00:00Z", parentReference={"id": "f1"}),
        "big": dict(id="big", name="big.bin", size=10**9, file={"mimeType": "application/octet-stream"},
                    lastModifiedDateTime="2024-03-03T10:00:00Z", parentReference={"id": "root"}),
    }
    CHILDREN = {"root": ["f1", "file1"], "f1": ["notes"]}
    BYTES = {"file1": FILE_CONTENT, "notes": b"# hi"}
    DOWNLOAD_HOST = "files.example"

    def __init__(self):
        super().__init__()
        self.download_auth_headers: list = []

    def __call__(self, req):
        if req.url.host == self.DOWNLOAD_HOST:  # pre-authenticated download URL on another origin
            self.requests.append(req)
            self.download_auth_headers.append(req.headers.get("authorization"))
            return httpx.Response(200, content=self.BYTES[req.url.path.rsplit("/", 1)[1]])
        return super().__call__(req)

    def route(self, req):
        path, q = req.url.path.removeprefix("/v1.0"), dict(req.url.params)
        if req.url.host != "graph.microsoft.com":
            return httpx.Response(404)
        m = re.fullmatch(r"/me/drive/(root|items/([^/]+))/children", path)
        if m:
            parent = m.group(2) or "root"
            ids = self.CHILDREN.get(parent, [])
            start, size = int(q.get("$skiptoken", 0)), int(q["$top"])
            body: dict = {"value": [self.FILES[i] for i in ids[start : start + size]]}
            if start + size < len(ids):
                body["@odata.nextLink"] = f"{GRAPH}{req.url.path.removeprefix('/v1.0')}?$top={size}&$skiptoken={start + size}"
            return httpx.Response(200, json=body)
        m = re.fullmatch(r"/me/drive/items/([^/]+)(/content)?", req.url.raw_path.decode().split("?")[0].removeprefix("/v1.0"))
        if m:
            if m.group(1) not in self.FILES:
                return httpx.Response(404, json={"error": {"code": "itemNotFound"}})
            if m.group(2):
                return httpx.Response(302, headers={"location": f"https://{self.DOWNLOAD_HOST}/dl/{m.group(1)}"})
            return httpx.Response(200, json=self.FILES[m.group(1)])
        if path == "/me/messages":
            term = q.get("$search", "").strip('"').lower()
            hits = [x for x in MAILS if term in (x["subject"] + x["text"]).lower()]
            start, size = int(q.get("$skip", 0)), int(q["$top"])
            body = {"value": [self._msg(x) for x in hits[start : start + size]]}
            if start + size < len(hits):
                body["@odata.nextLink"] = f"{GRAPH}/me/messages?$top={size}&$skip={start + size}" + (
                    f"&$search={q['$search']}" if "$search" in q else "")
            return httpx.Response(200, json=body)
        m = re.fullmatch(r"/me/messages/([^/]+)", path)
        if m:
            mail = next((x for x in MAILS if x["id"] == m.group(1)), None)
            if not mail:
                return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
            assert 'outlook.body-content-type="text"' in req.headers.get("prefer", "")
            return httpx.Response(200, json=self._msg(mail, full=True))
        return httpx.Response(404, json={})

    @staticmethod
    def _msg(mail, full=False):
        def rec(a):
            return {"emailAddress": {"address": a}}

        out = dict(id=mail["id"], conversationId=mail["thread"], subject=mail["subject"],
                   receivedDateTime=mail["date"].replace("Z", ".0000000Z"),
                   bodyPreview=mail["text"][:40],
                   **{"from": {"emailAddress": {"name": mail["sender_name"], "address": mail["sender"]}}})
        if full:
            out.update(toRecipients=[rec(a) for a in mail["to"]], ccRecipients=[rec(a) for a in mail["cc"]],
                       body={"contentType": "text", "content": mail["text"]})
        return out


def microsoft_env(tmp_path) -> Env:
    from core.connectors.microsoft import oauth2_config

    return build_env("microsoft", MicrosoftMock(), tmp_path,
                     lambda: oauth2_config("cid", "sec", "http://x/cb"), "me/drive/items/file1")


PROVIDERS: dict[str, Callable] = {"google": google_env, "microsoft": microsoft_env}
