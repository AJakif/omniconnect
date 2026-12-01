"""FileStore over Google Drive (API v3)."""

from __future__ import annotations

import re

from core.capabilities.base import Page
from core.capabilities.filestore import MAX_READ_BYTES, FileContent, FileInfo, FileStore
from core.connectors._adapter import ProviderAdapter
from core.errors import BadRequest
from core.util import clamp, iso_utc

FOLDER_MIME = "application/vnd.google-apps.folder"
_ID = re.compile(r"^[A-Za-z0-9_\-]{1,200}$")
_FIELDS = "id,name,mimeType,size,modifiedTime,parents,webViewLink"
# Google-native files have no bytes; export them to a portable format.
_EXPORTS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
    "application/vnd.google-apps.presentation": "text/plain",
}


class GoogleDriveFileStore(ProviderAdapter, FileStore):
    api_base = "https://www.googleapis.com/drive/v3"

    def list(self, folder_id: str | None = None, *, page_size: int = 50, page_token: str | None = None) -> Page[FileInfo]:
        folder = folder_id or "root"
        if not _ID.match(folder):  # folder id is interpolated into Drive's query language
            raise BadRequest("Invalid folder id.", provider="google")
        params = {
            "q": f"'{folder}' in parents and trashed=false",
            "pageSize": clamp(page_size, 1, 200),
            "fields": f"nextPageToken,files({_FIELDS})",
            "orderBy": "folder,name",
        }
        if page_token:
            params["pageToken"] = page_token
        data = self.session.request("GET", f"{self.api_base}/files", params=params).json()
        return Page([self._info(f) for f in data.get("files", [])], data.get("nextPageToken"))

    def read(self, file_id: str, *, max_bytes: int = MAX_READ_BYTES) -> FileContent:
        fid = self.seg(file_id)
        meta = self.session.request("GET", f"{self.api_base}/files/{fid}", params={"fields": _FIELDS}).json()
        info = self._info(meta)
        if info.is_folder:
            raise BadRequest("Cannot read a folder; use list().", provider="google")
        if info.size is not None and info.size > max_bytes:
            raise BadRequest(f"File is larger than the {max_bytes}-byte read limit.", provider="google")
        if (info.mime_type or "").startswith("application/vnd.google-apps."):
            export = _EXPORTS.get(info.mime_type or "")
            if not export:
                raise BadRequest("This Google file type cannot be read as content.", provider="google")
            resp = self.session.request("GET", f"{self.api_base}/files/{fid}/export", params={"mimeType": export})
            mime = export
        else:
            resp = self.session.request("GET", f"{self.api_base}/files/{fid}", params={"alt": "media"})
            mime = info.mime_type
        if len(resp.content) > max_bytes:
            raise BadRequest(f"File is larger than the {max_bytes}-byte read limit.", provider="google")
        return FileContent(info=info, content=resp.content, mime_type=mime)

    @staticmethod
    def _info(f: dict) -> FileInfo:
        size = f.get("size")
        return FileInfo(
            id=f["id"],
            name=f.get("name", ""),
            mime_type=f.get("mimeType"),
            size=int(size) if size is not None else None,
            modified_at=iso_utc(f.get("modifiedTime")),
            is_folder=f.get("mimeType") == FOLDER_MIME,
            parent_id=(f.get("parents") or [None])[0],
            web_url=f.get("webViewLink"),
        )
