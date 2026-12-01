"""MailBox over Outlook (Microsoft Graph v1.0)."""

from __future__ import annotations

from core.capabilities.base import Page
from core.capabilities.mailbox import MailBox, MailMessage, MailSummary
from core.connectors._adapter import ProviderAdapter
from core.connectors.microsoft.onedrive import GRAPH
from core.util import clamp, fmt_addr, iso_utc

_SUMMARY_FIELDS = "id,conversationId,subject,from,receivedDateTime,bodyPreview"
_FULL_FIELDS = _SUMMARY_FIELDS + ",toRecipients,ccRecipients,body"


def _addr(entry: dict | None) -> str:
    e = (entry or {}).get("emailAddress") or {}
    return fmt_addr(e.get("name"), e.get("address"))


class OutlookMailBox(ProviderAdapter, MailBox):
    api_base = GRAPH

    def search(self, query: str = "", *, limit: int = 20, page_token: str | None = None) -> Page[MailSummary]:
        if page_token:
            url, params = self.check_page_token_url(page_token), None
        else:
            url = f"{GRAPH}/me/messages"
            params = {"$top": clamp(limit, 1, 100), "$select": _SUMMARY_FIELDS}
            query = query.replace('"', " ").strip()  # quotes would break out of the $search phrase
            if query:
                params["$search"] = f'"{query}"'  # Graph forbids $orderby together with $search
            else:
                params["$orderby"] = "receivedDateTime desc"
        data = self.session.request("GET", url, params=params).json()
        return Page([self._summary(m) for m in data.get("value", [])], data.get("@odata.nextLink"))

    def read(self, message_id: str) -> MailMessage:
        m = self.session.request(
            "GET",
            f"{GRAPH}/me/messages/{self.seg(message_id)}",
            params={"$select": _FULL_FIELDS},
            headers={"Prefer": 'outlook.body-content-type="text"'},
        ).json()
        s = self._summary(m)
        body = m.get("body") or {}
        content = body.get("content")
        is_html = (body.get("contentType") or "").lower() == "html"
        return MailMessage(
            id=s.id,
            thread_id=s.thread_id,
            subject=s.subject,
            sender=s.sender,
            date=s.date,
            snippet=s.snippet,
            to=[a for a in map(_addr, m.get("toRecipients", [])) if a],
            cc=[a for a in map(_addr, m.get("ccRecipients", [])) if a],
            body_text=None if is_html else content,
            body_html=content if is_html else None,
        )

    @staticmethod
    def _summary(m: dict) -> MailSummary:
        return MailSummary(
            id=m["id"],
            thread_id=m.get("conversationId"),
            subject=m.get("subject") or "",
            sender=_addr(m.get("from")),
            date=iso_utc(m.get("receivedDateTime")),
            snippet=m.get("bodyPreview", ""),
        )
