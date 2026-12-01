"""FileStore over OneDrive (Microsoft Graph v1.0)."""

from __future__ import annotations

from core.capabilities.base import Page
from core.capabilities.filestore import MAX_READ_BYTES, FileContent, FileInfo, FileStore
from core.connectors._adapter import ProviderAdapter
from core.errors import BadRequest
from core.util import clamp, iso_utc

GRAPH = "https://graph.microsoft.com/v1.0"


class OneDriveFileStore(ProviderAdapter, FileStore):
    api_base = GRAPH

    def list(self, folder_id: str | None = None, *, page_size: int = 50, page_token: str | None = None) -> Page[FileInfo]:
        if page_token:
            url, params = self.check_page_token_url(page_token), None  # nextLink carries its own query
        else:
            where = "root" if not folder_id else f"items/{self.seg(folder_id)}"
            url, params = f"{GRAPH}/me/drive/{where}/children", {"$top": clamp(page_size, 1, 200)}
        data = self.session.request("GET", url, params=params).json()
        return Page([self._info(i) for i in data.get("value", [])], data.get("@odata.nextLink"))

    def read(self, file_id: str, *, max_bytes: int = MAX_READ_BYTES) -> FileContent:
        iid = self.seg(file_id)
        info = self._info(self.session.request("GET", f"{GRAPH}/me/drive/items/{iid}").json())
        if info.is_folder:
            raise BadRequest("Cannot read a folder; use list().", provider="microsoft")
        if info.size is not None and info.size > max_bytes:
            raise BadRequest(f"File is larger than the {max_bytes}-byte read limit.", provider="microsoft")
        resp = self.session.request("GET", f"{GRAPH}/me/drive/items/{iid}/content")
        if len(resp.content) > max_bytes:
            raise BadRequest(f"File is larger than the {max_bytes}-byte read limit.", provider="microsoft")
        return FileContent(info=info, content=resp.content, mime_type=info.mime_type)

    @staticmethod
    def _info(item: dict) -> FileInfo:
        is_folder = "folder" in item
        size = item.get("size")
        return FileInfo(
            id=item["id"],
            name=item.get("name", ""),
            mime_type=None if is_folder else (item.get("file") or {}).get("mimeType"),
            size=None if is_folder or size is None else int(size),
            modified_at=iso_utc(item.get("lastModifiedDateTime")),
            is_folder=is_folder,
            parent_id=(item.get("parentReference") or {}).get("id"),
            web_url=item.get("webUrl"),
        )
