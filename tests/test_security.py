"""Regression tests for the v0.1 security pass (see SECURITY.md)."""

import os
import re
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from core.api.app import create_app
from core.connectors.google import DEFAULT_SCOPES as GOOGLE_SCOPES
from core.connectors.microsoft import DEFAULT_SCOPES as MS_SCOPES
from core.service import ConfigError, ProviderCredentials, Settings
from core.session import ProviderSession
from core.vault import TokenRecord, TokenVault, VaultError, generate_key
from tests.conftest import H, NOAUTH, connect_flow
from tests.contract.providers import microsoft_env

ROOT = Path(__file__).resolve().parent.parent


def err(r):
    return r.json()["error"]


# ---- least privilege -------------------------------------------------------
def test_default_scopes_are_exactly_read_only():
    assert GOOGLE_SCOPES == [
        "openid",
        "email",
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/gmail.readonly",
    ]
    assert MS_SCOPES == ["offline_access", "Files.Read", "Mail.Read"]


def test_end_clients_cannot_choose_scopes(client):
    r = client.post("/v1/connect/google", json={"end_user": "a", "scopes": ["https://mail.google.com/"]})
    assert r.status_code == 200  # unknown field ignored...
    url = client.get(r.json()["connect_url"], follow_redirects=False, headers=NOAUTH).headers["location"]
    assert "mail.google.com" not in url and "readonly" in url  # ...and never reaches the provider


# ---- secrets handling ------------------------------------------------------
def test_settings_repr_hides_secrets(settings):
    text = repr(settings)
    for secret in (settings.api_key, settings.encryption_key, "gsec", "msec"):
        assert secret not in text


def test_weak_or_invalid_config_is_refused(settings):
    settings.encryption_key = "not-a-key"
    with pytest.raises(ConfigError, match="Fernet"):
        settings.validate()
    assert "not-a-key" not in str(pytest.raises(ConfigError, settings.validate).value)


@pytest.mark.parametrize(
    "url,ok",
    [("http://localhost:8080", True), ("http://127.0.0.1:8080", True), ("https://oc.example.com", True),
     ("http://oc.example.com", False), ("ftp://oc.example.com", False)],
)
def test_public_url_must_be_https_unless_localhost(settings, url, ok):
    settings.allow_insecure_public_url = False
    settings.public_url = url
    if ok:
        settings.validate()
    else:
        with pytest.raises(ConfigError):
            settings.validate()


def test_vault_key_rotation(tmp_path):
    db = str(tmp_path / "v.db")
    old, new = generate_key(), generate_key()
    TokenVault(db, key=old).put("alice", "google", TokenRecord("at", "rt"))
    assert TokenVault(db, key=f"{new},{old}").get("alice", "google").access_token == "at"  # new key + old still reads
    with pytest.raises(Exception):
        TokenVault(db, key=new).get("alice", "google")  # new alone cannot (old rows need re-save)
    rotated = TokenVault(db, key=f"{new},{old}")
    rotated.put("alice", "google", rotated.get("alice", "google"))  # re-save encrypts with the first key
    assert TokenVault(db, key=new).get("alice", "google").access_token == "at"


def test_invalid_vault_key_message_does_not_echo_key():
    with pytest.raises(VaultError) as e:
        TokenVault(":memory:", key="super-secret-looking-garbage")
    assert "garbage" not in str(e.value)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_vault_file_is_private(tmp_path):
    db = tmp_path / "v.db"
    TokenVault(str(db), key=generate_key())
    assert (db.stat().st_mode & 0o777) == 0o600


def test_no_secrets_committed():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    patterns = [r"AIza[0-9A-Za-z_\-]{35}", r"GOCSPX-[0-9A-Za-z_\-]{20,}", r"-----BEGIN [A-Z ]*PRIVATE KEY",
                r"gh[pousr]_[A-Za-z0-9]{30,}", r"sk-[A-Za-z0-9]{32,}", r"AKIA[0-9A-Z]{16}"]
    for f in files:
        if f.startswith(".claude/") or not Path(ROOT, f).is_file():
            continue
        try:
            text = Path(ROOT, f).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for p in patterns:
            assert not re.search(p, text), f"possible secret in {f}"
    assert ".env" not in files and not any(f.endswith(".db") for f in files)


# ---- HTTP surface ----------------------------------------------------------
def test_docs_and_schema_are_off_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json", headers=NOAUTH).status_code == 404


def test_docs_can_be_enabled(settings, world):
    settings.enable_docs = True
    with TestClient(create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world)))) as c:
        assert c.get("/openapi.json").status_code == 200


def test_hardening_headers_on_every_response(client):
    for r in (client.get("/healthz"), client.get("/v1/google/files"), client.get("/nope")):
        assert r.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"


def test_callback_error_param_is_sanitised(client):
    r = client.get("/v1/connect/google/callback", params={"error": "<script>alert(1)</script>"})
    assert err(r)["code"] == "auth_failed" and "<" not in err(r)["message"]


def test_unknown_provider_and_oversized_ids_rejected_on_connect(client):
    assert client.post("/v1/connect/dropbox", json={"end_user": "a"}).status_code == 404
    assert client.post("/v1/connect/google", json={"end_user": "x" * 300}).status_code == 400
    assert client.post("/v1/connect/google", json={"end_user": ""}).status_code == 400


@pytest.mark.parametrize("path", ["%2e%2e/x", "a/%2E%2E/b", "%252e%252e/x", "a%5Cb", "a\nb", "a\x00b", "x/../y"])
def test_raw_rejects_encoded_traversal_and_control_chars(tmp_path, path):
    env = microsoft_env(tmp_path)
    before = len(env.mock.requests)
    with pytest.raises(Exception) as e:
        env.files.raw("GET", path)
    assert e.value.code == "bad_request" and len(env.mock.requests) == before


# ---- credential handling under concurrency --------------------------------
def test_concurrent_calls_with_expired_token_refresh_exactly_once(tmp_path):
    from core.auth.oauth2 import OAuth2Strategy
    from core.connectors.google import oauth2_config

    refreshes = []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/token"):
            refreshes.append(1)
            time.sleep(0.05)
            return httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600})
        return httpx.Response(200, json={"ok": True})

    vault = TokenVault(str(tmp_path / "v.db"), key=generate_key())
    vault.put("alice", "google", TokenRecord("old", "rt", time.time() - 100))
    strategy = OAuth2Strategy(oauth2_config("c", "s", "http://x/cb"), vault, http=httpx.Client(transport=httpx.MockTransport(handler)))
    results = []

    def call():
        results.append(ProviderSession(strategy, "alice").request("GET", "https://example.test/api").status_code)

    threads = [threading.Thread(target=call) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [200] * 8 and len(refreshes) == 1


def test_provider_error_bodies_and_tokens_never_reach_clients(client, world):
    connect_flow(client)
    world.google.canned = [httpx.Response(500, text="stack trace: Bearer good rt secret-token")] * 10
    r = client.get("/v1/google/files", params={"end_user": "alice"})
    assert r.status_code == 502 and "stack trace" not in r.text and "secret-token" not in r.text
