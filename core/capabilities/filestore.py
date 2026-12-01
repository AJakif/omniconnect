"""FileStore: list and read files, identically across Google Drive and OneDrive."""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass

from core.capabilities.base import Capability, Page

MAX_READ_BYTES = 25 * 1024 * 1024


@dataclass
class FileInfo:
    id: str
    name: str
    mime_type: str | None
    size: int | None  # bytes; None when the provider doesn't report it
    modified_at: str | None  # ISO-8601 UTC
    is_folder: bool
    parent_id: str | None = None
    web_url: str | None = None


@dataclass
class FileContent:
    info: FileInfo
    content: bytes
    mime_type: str | None  # type of `content` (may differ from info for exported docs)


class FileStore(Capability):
    @abstractmethod
    def list(self, folder_id: str | None = None, *, page_size: int = 50, page_token: str | None = None) -> Page[FileInfo]:
        """List the children of a folder (root when `folder_id` is None)."""

    @abstractmethod
    def read(self, file_id: str, *, max_bytes: int = MAX_READ_BYTES) -> FileContent:
        """Read a file's bytes. Raises BadRequest for folders or files over `max_bytes`."""
