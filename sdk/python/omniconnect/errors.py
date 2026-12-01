"""SDK exceptions. The server's error shape maps 1:1 onto these."""

from __future__ import annotations


class OmniConnectError(Exception):
    code = "error"

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None,
                 provider: str | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.code = code or self.code
        self.status = status
        self.provider = provider
        self.retry_after = retry_after

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class Unauthorized(OmniConnectError):
    """The OmniConnect API key is missing or wrong."""


class NotConnected(OmniConnectError):
    """This end user has not connected the provider yet."""


class ReconnectRequired(OmniConnectError):
    """The stored grant is expired or revoked; send the user through connect again."""


class RateLimited(OmniConnectError):
    """Provider rate limit; see `retry_after` (seconds)."""


class NotFound(OmniConnectError):
    pass


class BadRequest(OmniConnectError):
    pass


class Forbidden(OmniConnectError):
    pass


class ProviderError(OmniConnectError):
    pass


class ConnectionFailed(OmniConnectError):
    """Could not reach the OmniConnect server."""


_BY_CODE = {
    "unauthorized": Unauthorized,
    "not_connected": NotConnected,
    "reconnect_required": ReconnectRequired,
    "rate_limited": RateLimited,
    "not_found": NotFound,
    "bad_request": BadRequest,
    "auth_failed": BadRequest,
    "forbidden": Forbidden,
    "provider_error": ProviderError,
}


def from_response(status: int, body: object) -> OmniConnectError:
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return OmniConnectError(f"Unexpected response from OmniConnect (HTTP {status}).", status=status)
    code = str(err.get("code", "error"))
    cls = _BY_CODE.get(code, OmniConnectError)
    return cls(str(err.get("message", "Unknown error.")), code=code, status=status,
               provider=err.get("provider"), retry_after=err.get("retry_after"))
