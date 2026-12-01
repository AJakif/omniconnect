"""MailBox over Gmail (API v1)."""

from __future__ import annotations

import base64
from email.utils import getaddresses

from core.capabilities.base import Page
from core.capabilities.mailbox import MailBox, MailMessage, MailSummary
from core.connectors._adapter import ProviderAdapter
from core.util import clamp, fmt_addr, fmt_header_addr, iso_from_millis


def _headers(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _decode(data: str) -> str:
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    return raw.decode("utf-8", errors="replace")


def _collect_bodies(part: dict, out: dict[str, str]) -> None:
    mime = part.get("mimeType", "")
    data = part.get("body", {}).get("data")
    if data and mime in ("text/plain", "text/html") and mime not in out and not part.get("filename"):
        out[mime] = _decode(data)
    for child in part.get("parts", []):
        _collect_bodies(child, out)


def _addrs(header: str | None) -> list[str]:
    return [fmt_addr(n, a) for n, a in getaddresses([header or ""]) if a]


class GmailMailBox(ProviderAdapter, MailBox):
    api_base = "https://gmail.googleapis.com/gmail/v1/users/me"

    def search(self, query: str = "", *, limit: int = 20, page_token: str | None = None) -> Page[MailSummary]:
        params: dict = {"maxResults": clamp(limit, 1, 100)}
        if query:
            params["q"] = query
        if page_token:
            params["pageToken"] = page_token
        listing = self.session.request("GET", f"{self.api_base}/messages", params=params).json()
        items = []
        for ref in listing.get("messages", []):
            msg = self.session.request(
                "GET",
                f"{self.api_base}/messages/{self.seg(ref['id'])}",
                params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
            ).json()
            items.append(self._summary(msg))
        return Page(items, listing.get("nextPageToken"))

    def read(self, message_id: str) -> MailMessage:
        msg = self.session.request(
            "GET", f"{self.api_base}/messages/{self.seg(message_id)}", params={"format": "full"}
        ).json()
        h = _headers(msg.get("payload", {}))
        bodies: dict[str, str] = {}
        _collect_bodies(msg.get("payload", {}), bodies)
        s = self._summary(msg)
        return MailMessage(
            id=s.id,
            thread_id=s.thread_id,
            subject=s.subject,
            sender=s.sender,
            date=s.date,
            snippet=s.snippet,
            to=_addrs(h.get("to")),
            cc=_addrs(h.get("cc")),
            body_text=bodies.get("text/plain"),
            body_html=bodies.get("text/html"),
        )

    @staticmethod
    def _summary(msg: dict) -> MailSummary:
        h = _headers(msg.get("payload", {}))
        return MailSummary(
            id=msg["id"],
            thread_id=msg.get("threadId"),
            subject=h.get("subject", ""),
            sender=fmt_header_addr(h.get("from", "")),
            date=iso_from_millis(msg.get("internalDate")),
            snippet=msg.get("snippet", ""),
        )
