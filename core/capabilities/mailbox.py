"""MailBox: search and read mail, identically across Gmail and Outlook."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field

from core.capabilities.base import Capability, Page


@dataclass
class MailSummary:
    id: str
    thread_id: str | None
    subject: str
    sender: str  # "Name <addr>" or bare address
    date: str | None  # ISO-8601 UTC
    snippet: str = ""


@dataclass
class MailMessage(MailSummary):
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    body_text: str | None = None
    body_html: str | None = None


class MailBox(Capability):
    @abstractmethod
    def search(self, query: str = "", *, limit: int = 20, page_token: str | None = None) -> Page[MailSummary]:
        """Free-text search over the mailbox (empty query = most recent)."""

    @abstractmethod
    def read(self, message_id: str) -> MailMessage:
        """Read one message in full."""
