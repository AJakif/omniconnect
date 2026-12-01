import time
from urllib.parse import parse_qs

import httpx
import pytest

from core.auth.oauth2 import OAuth2Strategy
from core.connectors.google import oauth2_config
from core.errors import NotConnected, ProviderError, RateLimited, ReconnectRequired
from core.session import ProviderSession
from core.vault import TokenNotFound, TokenRecord, TokenVault, generate_key


class FakeGoogle:
    """Token endpoint + revoke endpoint + a protected API, all in one mock transport."""

    def __init__(self):
        self.valid_access = {"fresh-access"}
        self.refresh_ok = True
        self.refresh_calls = 0
        self.revoked: list[str] = []
        self.api_script: list[httpx.Response] = []  # optional canned API replies
        self.api_calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/token"):
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["refresh_token"]:
                self.refresh_calls += 1
                if not self.refresh_ok:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={"access_token": "fresh-access", "expires_in": 3600})
        if url.endswith("/revoke"):
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200)
        if "/api" in url:
            self.api_calls += 1
            if self.api_script:
                return self.api_script.pop(0)
            if request.headers.get("authorization") == "Bearer fresh-access":
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(401, json={"error": "invalid_token"})
        return httpx.Response(404)


@pytest.fixture
def env(tmp_path):
    fake = FakeGoogle()
    vault = TokenVault(str(tmp_path / "v.db"), key=generate_key())
    http = httpx.Client(transport=httpx.MockTransport(fake.handler))
    cfg = oauth2_config("cid", "secret", "http://localhost/cb")
    # point provider URLs at the mock
    strategy = OAuth2Strategy(cfg, vault, http=http)
    sleeps: list[float] = []
    session = ProviderSession(strategy, "alice", sleep=sleeps.append)
    return fake, vault, strategy, session, sleeps


def store(vault, *, access="old-access", refresh="r1", expires_in=-10):
    vault.put("alice", "google", TokenRecord(access, refresh, time.time() + expires_in))


def test_expired_token_refreshed_transparently(env):
    fake, vault, _, session, _ = env
    store(vault, expires_in=-10)
    resp = session.request("GET", "https://example.test/api/x")
    assert resp.json() == {"ok": True}
    assert fake.refresh_calls == 1
    saved = vault.get("alice", "google")
    assert saved.access_token == "fresh-access" and saved.refresh_token == "r1"  # refresh token kept


def test_valid_token_not_refreshed(env):
    fake, vault, _, session, _ = env
    store(vault, access="fresh-access", expires_in=3600)
    session.request("GET", "https://example.test/api/x")
    assert fake.refresh_calls == 0


def test_401_with_unexpired_token_refreshes_once_and_retries(env):
    fake, vault, _, session, _ = env
    store(vault, access="revoked-elsewhere", expires_in=3600)
    assert session.request("GET", "https://example.test/api/x").status_code == 200
    assert fake.refresh_calls == 1 and fake.api_calls == 2


def test_refresh_rejected_means_reconnect_and_clears_token(env):
    fake, vault, _, session, _ = env
    fake.refresh_ok = False
    store(vault)
    with pytest.raises(ReconnectRequired, match="Google token expired or was revoked, user must reconnect"):
        session.request("GET", "https://example.test/api/x")
    with pytest.raises(TokenNotFound):
        vault.get("alice", "google")


def test_no_refresh_token_means_reconnect(env):
    _, vault, _, session, _ = env
    store(vault, refresh=None)
    with pytest.raises(ReconnectRequired):
        session.request("GET", "https://example.test/api/x")


def test_not_connected_is_clear(env):
    *_, session, _ = env
    with pytest.raises(NotConnected, match="user must connect"):
        session.request("GET", "https://example.test/api/x")


def test_revoke_invalidates_access(env):
    fake, vault, strategy, session, _ = env
    store(vault, access="fresh-access", expires_in=3600)
    assert strategy.revoke("alice") is True
    assert fake.revoked == ["r1"]  # provider told to revoke the refresh token
    with pytest.raises(NotConnected):
        session.request("GET", "https://example.test/api/x")
    assert strategy.revoke("alice") is False


def test_revoke_deletes_locally_even_if_provider_unreachable(tmp_path):
    vault = TokenVault(str(tmp_path / "v.db"), key=generate_key())

    def boom(request):
        raise httpx.ConnectError("down")

    strategy = OAuth2Strategy(
        oauth2_config("c", "s", "http://x/cb"), vault, http=httpx.Client(transport=httpx.MockTransport(boom))
    )
    store(vault)
    assert strategy.revoke("alice") is True
    assert not vault.exists("alice", "google")


def test_retries_429_honouring_retry_after_then_succeeds(env):
    fake, vault, _, session, sleeps = env
    store(vault, access="fresh-access", expires_in=3600)
    fake.api_script = [httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json={"ok": 1})]
    assert session.request("GET", "https://example.test/api/x").json() == {"ok": 1}
    assert sleeps == [2.0]


def test_persistent_429_raises_rate_limited_after_bounded_retries(env):
    fake, vault, _, session, sleeps = env
    store(vault, access="fresh-access", expires_in=3600)
    fake.api_script = [httpx.Response(429, headers={"retry-after": "1"}) for _ in range(10)]
    with pytest.raises(RateLimited) as e:
        session.request("GET", "https://example.test/api/x")
    assert fake.api_calls == 4 and e.value.retry_after == 1.0  # 1 try + 3 retries


def test_huge_retry_after_not_slept_on(env):
    fake, vault, _, session, sleeps = env
    store(vault, access="fresh-access", expires_in=3600)
    fake.api_script = [httpx.Response(429, headers={"retry-after": "3600"})]
    with pytest.raises(RateLimited) as e:
        session.request("GET", "https://example.test/api/x")
    assert sleeps == [] and e.value.retry_after == 3600.0


def test_5xx_retried_for_get_but_not_post(env):
    fake, vault, _, session, sleeps = env
    store(vault, access="fresh-access", expires_in=3600)
    fake.api_script = [httpx.Response(503), httpx.Response(200, json={})]
    assert session.request("GET", "https://example.test/api/x").status_code == 200
    fake.api_calls = 0
    fake.api_script = [httpx.Response(503), httpx.Response(200, json={})]
    with pytest.raises(ProviderError):
        session.request("POST", "https://example.test/api/x")
    assert fake.api_calls == 1


def test_error_messages_do_not_echo_provider_body(env):
    fake, vault, _, session, _ = env
    store(vault, access="fresh-access", expires_in=3600)
    fake.api_script = [httpx.Response(403, text="SECRET-INTERNAL-DETAIL")]
    with pytest.raises(Exception) as e:
        session.request("GET", "https://example.test/api/x")
    assert "SECRET" not in str(e.value) and e.value.code == "forbidden"
