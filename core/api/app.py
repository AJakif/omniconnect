"""REST API over the capability layer.

Auth: every /v1 call except the browser-facing connect callback needs
`Authorization: Bearer <OMNICONNECT_API_KEY>`. Errors always use one shape:
{"error": {"code", "message", "provider"?, "retry_after"?}}.
"""

from __future__ import annotations

import base64
import hmac
import logging
import re
from dataclasses import asdict
from typing import Any

import httpx
from pathlib import Path

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.errors import AuthError, BadRequest, OmniConnectError, Unauthorized
from core.service import OmniConnect, Settings
from core.vault import DEFAULT_TENANT

log = logging.getLogger("omniconnect")
WIDGET_JS = Path(__file__).parent / "static" / "omniconnect-connect.js"
BINDING_COOKIE = "oc_connect"

EndUser = Query(..., min_length=1, max_length=256, description="Your identifier for the end user")
Tenant = Query(DEFAULT_TENANT, min_length=1, max_length=256)


class ConnectBody(BaseModel):
    end_user: str = Field(min_length=1, max_length=256)
    tenant: str = Field(DEFAULT_TENANT, min_length=1, max_length=256)


class RawBody(BaseModel):
    end_user: str = Field(min_length=1, max_length=256)
    tenant: str = Field(DEFAULT_TENANT, min_length=1, max_length=256)
    capability: str = Field("files", pattern="^(files|mail)$")
    method: str = Field("GET", max_length=8)
    path: str = Field(min_length=1, max_length=2048)
    params: dict[str, Any] | None = None
    json_body: Any = Field(None, alias="json")


def create_app(settings: Settings | None = None, http: httpx.Client | None = None) -> FastAPI:
    svc = OmniConnect(settings or Settings.from_env(), http=http)
    api_key = svc.settings.api_key.encode()
    docs = svc.settings.enable_docs
    app = FastAPI(title="OmniConnect", version="0.1.0", docs_url="/docs" if docs else None,
                  openapi_url="/openapi.json" if docs else None, redoc_url=None)
    app.state.svc = svc

    def require_key(authorization: str | None = Header(None)) -> None:
        supplied = ""
        if authorization and authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        if not hmac.compare_digest(supplied.encode(), api_key):
            raise Unauthorized("Missing or invalid API key. Send 'Authorization: Bearer <OMNICONNECT_API_KEY>'.")

    auth = [Depends(require_key)]

    # ---- error contract ------------------------------------------------
    @app.exception_handler(OmniConnectError)
    async def _omni(_: Request, exc: OmniConnectError):
        headers = {"WWW-Authenticate": "Bearer"} if isinstance(exc, Unauthorized) else {}
        if exc.retry_after is not None:
            headers["Retry-After"] = str(int(exc.retry_after))
        return JSONResponse(exc.to_dict(), status_code=exc.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        fields = ", ".join(".".join(str(p) for p in e["loc"][1:]) or "request" for e in exc.errors())
        return JSONResponse(BadRequest(f"Invalid request: check {fields}.").to_dict(), status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
        return JSONResponse({"error": {"code": code, "message": str(exc.detail)}}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.exception("unhandled error")  # type only; no request data, tokens or bodies
        return JSONResponse({"error": {"code": "internal_error", "message": "Unexpected server error."}}, status_code=500)

    @app.middleware("http")
    async def _headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"  # callback URLs carry ?code=
        resp.headers["X-Frame-Options"] = "DENY"
        if not (docs and request.url.path in ("/docs", "/openapi.json")):
            resp.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return resp

    # ---- misc ----------------------------------------------------------
    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/v1/providers", dependencies=auth)
    def providers():
        return {"providers": svc.providers()}

    # ---- connect -------------------------------------------------------
    @app.post("/v1/connect/{provider}", dependencies=auth)
    def connect(provider: str, body: ConnectBody):
        """Create a connect session. Send the end user's browser to `connect_url`
        (or hand `connect_url` to the <omniconnect-connect> widget)."""
        return svc.create_connect_session(provider, body.end_user, body.tenant)

    def _finish(provider: str | None, exc: OmniConnectError | None, response: Response | None = None):
        target = svc.post_connect_redirect(
            provider=provider or "", **({"error": exc.code} if exc else {"connected": "true"})
        )
        if target:
            out = RedirectResponse(target, status_code=303)
            out.delete_cookie(BINDING_COOKIE, path="/v1/connect")
            return out
        if exc:
            raise exc
        return {"connected": True, "provider": provider}

    @app.get("/v1/connect/start")
    def connect_start(session: str = Query(..., min_length=8, max_length=256)):
        # Browser-facing: the single-use session token is the credential (not the API key).
        try:
            url, binding, _ = svc.start_from_session(session)
        except OmniConnectError as exc:
            return _finish(None, exc)
        out = RedirectResponse(url, status_code=302)
        out.set_cookie(
            BINDING_COOKIE, binding, max_age=600, path="/v1/connect", httponly=True, samesite="lax",
            secure=svc.settings.public_url.startswith("https://"),
        )
        return out

    @app.get("/v1/connect/{provider}/callback")
    def callback(
        request: Request,
        provider: str,
        state: str | None = Query(None, max_length=512),
        code: str | None = Query(None, max_length=4096),
        error: str | None = Query(None, max_length=128),
    ):
        # Browser-facing (no API key); protected by single-use state + the browser-binding cookie.
        try:
            svc.strategy(provider)
            if error or not state or not code:
                safe = re.sub(r"[^A-Za-z0-9_.-]", "", error or "") or "missing_code"
                raise AuthError(
                    f"{provider.title()} did not authorize the connection ({safe}).",
                    provider=provider,
                )
            svc.complete_connect(provider, state, code, request.cookies.get(BINDING_COOKIE))
        except OmniConnectError as exc:
            return _finish(provider, exc)
        return _finish(provider, None)

    @app.get("/widget/omniconnect-connect.js", include_in_schema=False)
    def widget_js():
        return FileResponse(WIDGET_JS, media_type="text/javascript")

    @app.get("/v1/connections/{provider}", dependencies=auth)
    def connection_status(provider: str, end_user: str = EndUser, tenant: str = Tenant):
        return {"provider": provider, "end_user": end_user, "connected": svc.is_connected(provider, end_user, tenant)}

    @app.delete("/v1/connections/{provider}", dependencies=auth)
    def disconnect(provider: str, end_user: str = EndUser, tenant: str = Tenant):
        return {"provider": provider, "end_user": end_user, "revoked": svc.revoke(provider, end_user, tenant)}

    # ---- FileStore -----------------------------------------------------
    @app.get("/v1/{provider}/files", dependencies=auth)
    def list_files(
        provider: str,
        end_user: str = EndUser,
        tenant: str = Tenant,
        folder_id: str | None = Query(None, max_length=512),
        page_size: int = Query(50, ge=1, le=200),
        page_token: str | None = Query(None, max_length=4096),
    ):
        page = svc.files(provider, end_user, tenant).list(folder_id, page_size=page_size, page_token=page_token)
        return {"items": [asdict(i) for i in page.items], "next_page_token": page.next_page_token}

    @app.get("/v1/{provider}/files/{file_id}", dependencies=auth)
    def read_file(provider: str, file_id: str, end_user: str = EndUser, tenant: str = Tenant):
        out = svc.files(provider, end_user, tenant).read(file_id)
        return {
            "info": asdict(out.info),
            "mime_type": out.mime_type,
            "content_base64": base64.b64encode(out.content).decode(),
        }

    # ---- MailBox -------------------------------------------------------
    @app.get("/v1/{provider}/messages", dependencies=auth)
    def search_mail(
        provider: str,
        end_user: str = EndUser,
        tenant: str = Tenant,
        q: str = Query("", max_length=1024),
        limit: int = Query(20, ge=1, le=100),
        page_token: str | None = Query(None, max_length=4096),
    ):
        page = svc.mail(provider, end_user, tenant).search(q, limit=limit, page_token=page_token)
        return {"items": [asdict(i) for i in page.items], "next_page_token": page.next_page_token}

    @app.get("/v1/{provider}/messages/{message_id}", dependencies=auth)
    def read_mail(provider: str, message_id: str, end_user: str = EndUser, tenant: str = Tenant):
        return asdict(svc.mail(provider, end_user, tenant).read(message_id))

    # ---- raw passthrough ----------------------------------------------
    @app.post("/v1/{provider}/raw", dependencies=auth)
    def raw(provider: str, body: RawBody):
        cap = svc.files if body.capability == "files" else svc.mail
        out = cap(provider, body.end_user, body.tenant).raw(body.method, body.path, params=body.params, json=body.json_body)
        return asdict(out)

    return app


def app_factory() -> FastAPI:  # uvicorn --factory core.api.app:app_factory
    return create_app()
