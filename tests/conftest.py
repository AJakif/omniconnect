"""Shared end-to-end fixture: the real app + service wired to mocked Google/Microsoft."""

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from core.api.app import create_app
from core.service import ProviderCredentials, Settings
from core.vault import generate_key
from tests.contract.providers import GoogleMock, MicrosoftMock

API_KEY = "test-api-key-0123456789abcdef"
H = {"Authorization": f"Bearer {API_KEY}"}


class World:
    """Routes every outbound call to the right fake provider."""

    def __init__(self):
        self.google, self.microsoft = GoogleMock(), MicrosoftMock()
        self.token_requests: list[dict] = []
        self.revoked: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host = req.url.host
        if host in ("oauth2.googleapis.com", "login.microsoftonline.com"):
            if req.url.path.endswith("/revoke"):
                self.revoked.append(parse_qs(req.content.decode())["token"][0])
                return httpx.Response(200)
            form = parse_qs(req.content.decode())
            self.token_requests.append(form)
            if form.get("code") == ["bad-code"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "good", "refresh_token": "rt", "expires_in": 3600})
        if host in ("www.googleapis.com", "gmail.googleapis.com"):
            return self.google(req)
        return self.microsoft(req)


@pytest.fixture
def world():
    return World()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        api_key=API_KEY,
        encryption_key=generate_key(),
        providers={"google": ProviderCredentials("gid", "gsec"), "microsoft": ProviderCredentials("mid", "msec")},
        db_path=str(tmp_path / "omni.db"),
        public_url="http://testserver",
        allow_insecure_public_url=True,
    )


@pytest.fixture
def client(settings, world):
    app = create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world)))
    with TestClient(app) as c:
        c.headers.update(H)
        yield c


NOAUTH = {"Authorization": ""}


def start_in_browser(browser, connect_url):
    """The browser opens our start URL, gets a binding cookie, is redirected to the provider.
    Returns the provider's `state`."""
    start = browser.get(connect_url, follow_redirects=False, headers=NOAUTH)
    assert start.status_code == 302, start.text
    assert start.headers["location"].startswith(("https://accounts.google.com/", "https://login.microsoftonline.com/"))
    return parse_qs(urlparse(start.headers["location"]).query)["state"][0]


def callback_in_browser(browser, provider, state, code="auth-code"):
    return browser.get(
        f"/v1/connect/{provider}/callback", params={"state": state, "code": code}, headers=NOAUTH, follow_redirects=False
    )


def connect_flow(client, provider="google", end_user="alice", code="auth-code", browser=None):
    """Do what a real flow does: backend creates a session, browser starts it, provider
    redirects back to the callback. `browser` defaults to the same client (shared cookies)."""
    r = client.post(f"/v1/connect/{provider}", json={"end_user": end_user})
    assert r.status_code == 200, r.text
    browser = browser or client
    state = start_in_browser(browser, r.json()["connect_url"])
    return callback_in_browser(browser, provider, state, code)
