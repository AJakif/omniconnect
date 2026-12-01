"""OmniConnect service facade: wires settings, vault, connectors and capabilities.

The REST API is a thin layer over this; the Python SDK is a client of the REST API.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

import httpx

import core.connectors.google  # noqa: F401  (registers connector)
import core.connectors.microsoft  # noqa: F401
from core.auth.oauth2 import OAuth2Strategy
from core.capabilities.filestore import FileStore
from core.capabilities.mailbox import MailBox
from core.connectors import get_connector
from core.errors import BadRequest, NotFound, OmniConnectError
from core.session import ProviderSession
from core.vault import DEFAULT_TENANT, TokenVault

MIN_API_KEY_LEN = 24
SESSION_TTL_SECONDS = 600
_SESSIONS_NS = "connect_session"


class ConfigError(Exception):
    pass


@dataclass
class ProviderCredentials:
    client_id: str
    client_secret: str = field(repr=False)


@dataclass
class Settings:
    api_key: str = field(repr=False)
    encryption_key: str = field(repr=False)
    providers: dict[str, ProviderCredentials] = field(default_factory=dict)
    db_path: str = "./data/omniconnect.db"
    public_url: str = "http://localhost:8080"
    post_connect_url: str | None = None  # where the browser lands after connect (fixed, never from a request)
    ms_tenant: str = "common"
    enable_docs: bool = False  # /docs and /openapi.json are off by default
    allow_insecure_public_url: bool = False

    def validate(self) -> None:
        if len(self.api_key) < MIN_API_KEY_LEN:
            raise ConfigError(f"OMNICONNECT_API_KEY must be at least {MIN_API_KEY_LEN} characters.")
        if not self.encryption_key:
            raise ConfigError("OMNICONNECT_ENCRYPTION_KEY is required.")
        if not self.providers:
            raise ConfigError(
                "No providers configured. Set OMNICONNECT_GOOGLE_CLIENT_ID/_SECRET and/or "
                "OMNICONNECT_MICROSOFT_CLIENT_ID/_SECRET."
            )
        for url in (self.public_url, self.post_connect_url):
            if url and urlsplit(url).scheme not in ("http", "https"):
                raise ConfigError("PUBLIC_URL / POST_CONNECT_URL must be http(s) URLs.")
        pub = urlsplit(self.public_url)
        if pub.scheme == "http" and pub.hostname not in ("localhost", "127.0.0.1", "::1")                 and not self.allow_insecure_public_url:
            raise ConfigError(
                "OMNICONNECT_PUBLIC_URL must be https unless it is localhost "
                "(OAuth codes and connect sessions would cross the network in clear text)."
            )
        from core.vault import VaultError, TokenVault

        try:
            TokenVault(":memory:", key=self.encryption_key).close()
        except VaultError as exc:
            raise ConfigError(str(exc)) from None

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        env = os.environ if env is None else env
        providers = {}
        for name in ("google", "microsoft"):
            cid, sec = env.get(f"OMNICONNECT_{name.upper()}_CLIENT_ID"), env.get(f"OMNICONNECT_{name.upper()}_CLIENT_SECRET")
            if cid and sec:
                providers[name] = ProviderCredentials(cid, sec)
        s = cls(
            api_key=env.get("OMNICONNECT_API_KEY", ""),
            encryption_key=env.get("OMNICONNECT_ENCRYPTION_KEY", ""),
            providers=providers,
            db_path=env.get("OMNICONNECT_DB", "./data/omniconnect.db"),
            public_url=env.get("OMNICONNECT_PUBLIC_URL", "http://localhost:8080").rstrip("/"),
            post_connect_url=env.get("OMNICONNECT_POST_CONNECT_URL") or None,
            ms_tenant=env.get("OMNICONNECT_MICROSOFT_TENANT", "common"),
            enable_docs=env.get("OMNICONNECT_ENABLE_DOCS") == "1",
            allow_insecure_public_url=env.get("OMNICONNECT_ALLOW_INSECURE_URL") == "1",
        )
        s.validate()
        return s


def _check_id(value: str, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise BadRequest(f"{what} must be a non-empty string of at most 256 characters.")
    return value


class OmniConnect:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        settings.validate()
        self.settings = settings
        self.http = http or httpx.Client(timeout=20)
        self.vault = TokenVault(settings.db_path, key=settings.encryption_key)
        self._strategies: dict[str, OAuth2Strategy] = {}
        for name, creds in settings.providers.items():
            connector = get_connector(name)
            redirect = f"{settings.public_url}/v1/connect/{name}/callback"
            kwargs = {"ms_tenant": settings.ms_tenant} if name == "microsoft" else {}
            cfg = connector.oauth2_config(creds.client_id, creds.client_secret, redirect, **kwargs)
            self._strategies[name] = OAuth2Strategy(cfg, self.vault, http=self.http)

    # ---- lookup --------------------------------------------------------
    def providers(self) -> list[dict]:
        return [get_connector(n).manifest for n in self._strategies]

    def strategy(self, provider: str) -> OAuth2Strategy:
        try:
            return self._strategies[provider]
        except KeyError:
            raise NotFound(f"Provider {provider[:40]!r} is not available.") from None

    def session(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> ProviderSession:
        return ProviderSession(self.strategy(provider), _check_id(end_user, "end_user"), _check_id(tenant, "tenant"))

    # ---- capabilities --------------------------------------------------
    def files(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> FileStore:
        return get_connector(self.strategy(provider).config.connector_id).file_store(self.session(provider, end_user, tenant))

    def mail(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> MailBox:
        return get_connector(self.strategy(provider).config.connector_id).mail_box(self.session(provider, end_user, tenant))

    # ---- connect lifecycle ----------------------------------------------
    # Every flow starts at OUR /v1/connect/start URL so the browser gets a binding cookie
    # before going to the provider (prevents login-CSRF / account-linking attacks).
    def create_connect_session(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> dict:
        """Short-lived single-use token a browser can use to START a connect flow
        without ever holding the developer's API key."""
        self.strategy(provider)
        token = "ocs_" + secrets.token_urlsafe(32)
        self.vault.one_time.put(
            _SESSIONS_NS,
            token,
            {"p": provider, "u": _check_id(end_user, "end_user"), "t": _check_id(tenant, "tenant")},
            SESSION_TTL_SECONDS,
        )
        return {
            "session_token": token,
            "connect_url": f"{self.settings.public_url}/v1/connect/start?session={token}",
            "expires_in": SESSION_TTL_SECONDS,
        }

    def connect_url(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> str:
        return self.create_connect_session(provider, end_user, tenant)["connect_url"]

    def start_from_session(self, token: str) -> tuple[str, str, str]:
        """Consume a session. Returns (provider_authorize_url, binding_nonce, provider)."""
        data = self.vault.one_time.pop(_SESSIONS_NS, token)
        if data is None:
            raise BadRequest("Connect session is invalid, expired or already used.")
        binding = secrets.token_urlsafe(24)
        url = self.strategy(data["p"]).start_connect(data["u"], data["t"], binding=binding)
        return url, binding, data["p"]

    def complete_connect(self, provider: str, state: str, code: str, binding: str | None = None) -> None:
        self.strategy(provider).complete_connect(state, code, binding)

    def is_connected(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> bool:
        self.strategy(provider)
        return self.vault.exists(_check_id(end_user, "end_user"), provider, tenant)

    def revoke(self, provider: str, end_user: str, tenant: str = DEFAULT_TENANT) -> bool:
        return self.strategy(provider).revoke(_check_id(end_user, "end_user"), _check_id(tenant, "tenant"))

    # ---- post-connect redirect -----------------------------------------
    def post_connect_redirect(self, **params: str) -> str | None:
        base = self.settings.post_connect_url
        if not base:
            return None
        parts = urlsplit(base)
        query = parse_qsl(parts.query) + [(k, v) for k, v in params.items() if v]
        return urlunsplit(parts._replace(query=urlencode(query)))
