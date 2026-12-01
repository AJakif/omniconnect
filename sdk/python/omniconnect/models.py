"""Plain dataclasses mirroring the REST API's JSON. No logic beyond parsing."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field, fields
from typing import Any, Generic, List, Optional, TypeVar

T = TypeVar("T")


def _build(cls, data: dict):
    names = {f.name for f in fields(cls)}  # ignore unknown keys: newer servers stay compatible
    return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class FileInfo:
    id: str
    name: str
    mime_type: Optional[str]
    size: Optional[int]
    modified_at: Optional[str]
    is_folder: bool
    parent_id: Optional[str] = None
    web_url: Optional[str] = None


@dataclass
class FileContent:
    info: FileInfo
    content: bytes
    mime_type: Optional[str]

    @classmethod
    def from_json(cls, d: dict) -> "FileContent":
        return cls(_build(FileInfo, d["info"]), base64.b64decode(d["content_base64"]), d.get("mime_type"))


@dataclass
class MailSummary:
    id: str
    thread_id: Optional[str]
    subject: str
    sender: str
    date: Optional[str]
    snippet: str = ""


@dataclass
class MailMessage(MailSummary):
    to: List[str] = field(default_factory=list)
    cc: List[str] = field(default_factory=list)
    body_text: Optional[str] = None
    body_html: Optional[str] = None


@dataclass
class Page(Generic[T]):
    items: List[T]
    next_page_token: Optional[str] = None


@dataclass
class RawResponse:
    status_code: int
    json: Any = None
    text: Optional[str] = None
    headers: dict = field(default_factory=dict)


def parse(cls, data: dict):
    return _build(cls, data)
