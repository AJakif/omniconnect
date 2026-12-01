import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from core.api.app import create_app
from tests.conftest import H, connect_flow


def err(r):
    return r.json()["error"]


def test_connect_then_search_and_read_mail_end_to_end(client):
    assert connect_flow(client).json() == {"connected": True, "provider": "google"}
    assert client.get("/v1/connections/google", params={"end_user": "alice"}).json()["connected"] is True

    found = client.get("/v1/google/messages", params={"end_user": "alice", "q": "invoice"}).json()
    assert [m["subject"] for m in found["items"]] == ["Invoice March"]
    msg = client.get(f"/v1/google/messages/{found['items'][0]['id']}", params={"end_user": "alice"}).json()
    assert "Please pay invoice 42" in msg["body_text"] and msg["to"] == ["bob@x.test", "dan@x.test"]


@pytest.mark.parametrize("provider", ["google", "microsoft"])
def test_files_same_api_for_both_providers(client, provider):
    connect_flow(client, provider)
    items = client.get(f"/v1/{provider}/files", params={"end_user": "alice"}).json()["items"]
    assert [i["name"] for i in items] == ["Docs", "report.txt"]
    out = client.get(f"/v1/{provider}/files/file1", params={"end_user": "alice"}).json()
    assert base64.b64decode(out["content_base64"]) == b"hello world" and out["info"]["size"] == 11


def test_pagination_tokens_round_trip_over_http(client):
    connect_flow(client, "microsoft")
    first = client.get("/v1/microsoft/files", params={"end_user": "alice", "page_size": 1}).json()
    second = client.get(
        "/v1/microsoft/files", params={"end_user": "alice", "page_size": 1, "page_token": first["next_page_token"]}
    ).json()
    assert [first["items"][0]["name"], second["items"][0]["name"]] == ["Docs", "report.txt"]


def test_raw_passthrough(client):
    connect_flow(client)
    r = client.post("/v1/google/raw", json={"end_user": "alice", "capability": "files", "path": "files/file1"})
    assert r.status_code == 200 and r.json()["json"]["name"] == "report.txt"
    bad = client.post("/v1/google/raw", json={"end_user": "alice", "path": "https://evil.test/"})
    assert bad.status_code == 400 and err(bad)["code"] == "bad_request"


# ---- error contract ------------------------------------------------------
def test_not_connected_error_shape(client):
    r = client.get("/v1/google/messages", params={"end_user": "nobody"})
    assert r.status_code == 401
    assert err(r) == {
        "code": "not_connected",
        "message": "No Google connection for this user, user must connect.",
        "provider": "google",
    }


def test_expired_and_revoked_by_provider_says_reconnect(client, world):
    connect_flow(client)
    world.google.canned = [httpx.Response(401), httpx.Response(401)]
    r = client.get("/v1/google/files", params={"end_user": "alice"})
    assert r.status_code == 401 and err(r)["code"] == "reconnect_required" and "user must reconnect" in err(r)["message"]


def test_rate_limit_error_has_retry_after(client, world):
    connect_flow(client)
    world.google.canned = [httpx.Response(429, headers={"retry-after": "120"})]
    r = client.get("/v1/google/files", params={"end_user": "alice"})
    assert r.status_code == 429 and err(r)["retry_after"] == 120.0 and r.headers["retry-after"] == "120"


def test_provider_not_found_and_validation_errors_use_same_shape(client):
    assert err(client.get("/v1/dropbox/files", params={"end_user": "a"}))["code"] == "not_found"
    r = client.get("/v1/google/files")  # missing end_user
    assert r.status_code == 400 and err(r)["code"] == "bad_request"
    assert err(client.get("/v1/nothing/here/at/all"))["code"] == "not_found"


def test_unexpected_exception_does_not_leak_details(settings, world, monkeypatch):
    app = create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world)))
    monkeypatch.setattr(app.state.svc, "providers", lambda: 1 / 0)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/v1/providers", headers=H)
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error" and "division" not in r.text


# ---- connect callback ----------------------------------------------------
def test_callback_rejects_forged_replayed_and_denied(client):
    assert err(client.get("/v1/connect/google/callback", params={"state": "forged", "code": "x"}))["code"] == "auth_failed"
    assert err(client.get("/v1/connect/google/callback", params={"error": "access_denied"}))["code"] == "auth_failed"
    assert connect_flow(client, code="bad-code").status_code == 400
    assert client.get("/v1/connections/google", params={"end_user": "alice"}).json()["connected"] is False


def test_callback_redirects_to_configured_url_only(settings, world):
    settings.post_connect_url = "https://app.example/done?x=1"
    app = create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world)))
    with TestClient(app, follow_redirects=False) as c:
        c.headers.update(H)
        r = connect_flow(c)
        assert r.status_code == 303
        assert r.headers["location"] == "https://app.example/done?x=1&provider=google&connected=true"
        bad = connect_flow(c, code="bad-code")
        assert bad.headers["location"].endswith("provider=google&error=auth_failed")


# ---- disconnect ----------------------------------------------------------
def test_disconnect_revokes_and_blocks_further_calls(client, world):
    connect_flow(client)
    r = client.delete("/v1/connections/google", params={"end_user": "alice"})
    assert r.json()["revoked"] is True and world.revoked == ["rt"]
    assert err(client.get("/v1/google/files", params={"end_user": "alice"}))["code"] == "not_connected"
    assert client.delete("/v1/connections/google", params={"end_user": "alice"}).json()["revoked"] is False


def test_users_are_isolated(client):
    connect_flow(client, end_user="alice")
    assert err(client.get("/v1/google/files", params={"end_user": "bob"}))["code"] == "not_connected"


# ---- API key -------------------------------------------------------------
@pytest.mark.parametrize("hdr", ["", "Bearer", "Bearer wrong", "Basic abc", "bearer " + "x" * 28])
def test_api_requires_valid_key(client, hdr):
    calls = [
        ("GET", "/v1/providers"),
        ("GET", "/v1/google/files?end_user=a"),
        ("POST", "/v1/connect/google"),
        ("DELETE", "/v1/connections/google?end_user=a"),
        ("POST", "/v1/google/raw"),
    ]
    for method, url in calls:
        r = client.request(method, url, headers={"Authorization": hdr}, json={})
        assert r.status_code == 401 and err(r)["code"] == "unauthorized", (method, url)
        assert r.headers["www-authenticate"] == "Bearer"


def test_healthz_is_public_and_responses_not_cacheable(client):
    r = client.get("/healthz", headers={"Authorization": ""})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"


def test_app_refuses_weak_or_missing_config(settings):
    from core.service import ConfigError

    settings.api_key = "short"
    with pytest.raises(ConfigError):
        create_app(settings)
    settings.api_key = "x" * 30
    settings.providers = {}
    with pytest.raises(ConfigError):
        create_app(settings)
