"""Unified error contract.

Every failure a developer can hit is an OmniConnectError with a stable `code`,
a human-readable `message` ("Google token expired, user must reconnect") and an
HTTP status used by the REST layer. Raw provider bodies are never echoed.
"""

from __future__ import annotations


class OmniConnectError(Exception):
    code = "error"
    status = 500

    def __init__(self, message: str, *, provider: str | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.retry_after = retry_after

    def to_dict(self) -> dict:
        body: dict = {"code": self.code, "message": self.message}
        if self.provider:
            body["provider"] = self.provider
        if self.retry_after is not None:
            body["retry_after"] = self.retry_after
        return {"error": body}


class BadRequest(OmniConnectError):
    code, status = "bad_request", 400


class AuthError(OmniConnectError):
    """Connect/token-exchange failure."""

    code, status = "auth_failed", 400

    def __init__(self, message: str, *, provider: str | None = None, provider_error: str | None = None):
        super().__init__(message, provider=provider)
        self.provider_error = provider_error


class NotConnected(OmniConnectError):
    code, status = "not_connected", 401


class ReconnectRequired(OmniConnectError):
    code, status = "reconnect_required", 401


class Forbidden(OmniConnectError):
    code, status = "forbidden", 403


class NotFound(OmniConnectError):
    code, status = "not_found", 404


class RateLimited(OmniConnectError):
    code, status = "rate_limited", 429


class ProviderError(OmniConnectError):
    code, status = "provider_error", 502


class Unauthorized(OmniConnectError):
    """Missing or wrong OmniConnect API key (not a provider credential)."""

    code, status = "unauthorized", 401
