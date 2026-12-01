"""Unified capability interfaces that connectors implement (FileStore, MailBox, ...)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass
class Page(Generic[T]):
    items: list[T]
    next_page_token: str | None = None


@dataclass
class RawResponse:
    """Result of the raw-passthrough escape hatch."""

    status_code: int
    json: Any = None
    text: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


class Capability(ABC):
    """Base class for all capability interfaces.

    Every capability exposes `raw()`: a documented escape hatch that sends an
    authenticated request to the provider's own API, for anything the unified
    interface does not cover. `path` is relative to the provider API root.
    """

    @abstractmethod
    def raw(
        self, method: str, path: str, *, params: dict | None = None, json: Any = None
    ) -> RawResponse: ...
