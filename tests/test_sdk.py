"""The SDK is exercised against the real API app (no parallel logic to drift)."""

import httpx
import pytest
from fastapi.testclient import TestClient

import omniconnect as oc_mod
from core.api.app import create_app
from omniconnect import (
    FileContent,
    MailMessage,
    NotConnected,
    OmniConnect,
    Page,
    RateLimited,
    ReconnectRequired,
    Unauthorized,
)
from tests.conftest import API_KEY, callback_in_browser, start_in_browser


@pytest.fixture
def http(settings, world):
    # No default headers: the SDK itself must send the API key.
    app = create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world)))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def oc(http):
    return OmniConnect("http://testserver", API_KEY, http=http)


def browser_connect(http, oc, provider, user, code="auth-code"):
    state = start_in_browser(http, oc.connect_url(provider, user))  # browser: no API key
    assert callback_in_browser(http, provider, state, code).status_code == 200


def test_quickstart_sequence_connect_then_mail_search(oc, http):
    url = oc.connect_url("google", end_user="alice")
    assert "/v1/connect/start?session=ocs_" in url
    assert oc.connect_session("google", "alice")["expires_in"] == 600
    assert oc.is_connected("google", "alice") is False
    browser_connect(http, oc, "google", "alice")
    assert oc.is_connected("google", "alice") is True

    page = oc.mail("google", "alice").search("invoice")
    assert isinstance(page, Page) and [m.subject for m in page.items] == ["Invoice March"]
    msg = oc.mail("google", "alice").read(page.items[0].id)
    assert isinstance(msg, MailMessage) and msg.cc == ["cfo@x.test"] and "invoice 42" in msg.body_text


@pytest.mark.parametrize("provider", ["google", "microsoft"])
def test_files_list_and_read_identical_across_providers(oc, http, provider):
    browser_connect(http, oc, provider, "alice")
    files = oc.files(provider, "alice")
    items = files.list().items
    assert [f.name for f in items] == ["Docs", "report.txt"] and items[0].is_folder
    out = files.read("file1")
    assert isinstance(out, FileContent) and out.content == b"hello world" and out.info.size == 11
    assert files.list(page_size=1).next_page_token


def test_raw_escape_hatch(oc, http):
    browser_connect(http, oc, "google", "alice")
    r = oc.files("google", "alice").raw("GET", "files/file1")
    assert r.status_code == 200 and r.json["name"] == "report.txt"


def test_typed_errors(oc, http, world):
    with pytest.raises(NotConnected) as e:
        oc.mail("google", "ghost").search("x")
    assert e.value.code == "not_connected" and e.value.status == 401 and e.value.provider == "google"
    assert "user must connect" in str(e.value)

    browser_connect(http, oc, "google", "alice")
    world.google.canned = [httpx.Response(401), httpx.Response(401)]
    with pytest.raises(ReconnectRequired, match="user must reconnect"):
        oc.files("google", "alice").list()

    world.google.canned = [httpx.Response(429, headers={"retry-after": "90"})]
    with pytest.raises(RateLimited) as e:
        oc.files("google", "alice").list()
    assert e.value.retry_after == 90.0


def test_wrong_api_key_is_unauthorized(http):
    with pytest.raises(Unauthorized):
        OmniConnect("http://testserver", "nope", http=http).is_connected("google", "a")


def test_disconnect(oc, http):
    browser_connect(http, oc, "google", "alice")
    assert oc.disconnect("google", "alice") is True
    assert oc.is_connected("google", "alice") is False
    assert oc.disconnect("google", "alice") is False


def test_unreachable_server_gives_clear_error():
    def boom(req):
        raise httpx.ConnectError("refused")

    client = OmniConnect("http://localhost:1", "k", http=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(oc_mod.ConnectionFailed, match="Could not reach OmniConnect"):
        client.is_connected("google", "a")


def test_key_never_in_repr_and_ids_are_url_encoded(oc, http):
    assert API_KEY not in repr(oc)
    browser_connect(http, oc, "google", "alice")
    with pytest.raises(oc_mod.NotFound):
        oc.files("google", "alice").read("../../x/y")  # encoded into one path segment
