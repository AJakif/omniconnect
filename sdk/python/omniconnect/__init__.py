"""OmniConnect Python SDK."""

from .client import Files, Mail, OmniConnect
from .errors import (
    BadRequest,
    ConnectionFailed,
    Forbidden,
    NotConnected,
    NotFound,
    OmniConnectError,
    ProviderError,
    RateLimited,
    ReconnectRequired,
    Unauthorized,
)
from .models import FileContent, FileInfo, MailMessage, MailSummary, Page, RawResponse

__version__ = "0.1.0"

__all__ = [
    "OmniConnect", "Files", "Mail",
    "OmniConnectError", "Unauthorized", "NotConnected", "ReconnectRequired", "RateLimited",
    "NotFound", "BadRequest", "Forbidden", "ProviderError", "ConnectionFailed",
    "FileInfo", "FileContent", "MailSummary", "MailMessage", "Page", "RawResponse",
]
