from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from core.auth.oauth2 import OAuth2Strategy
from core.connectors.microsoft import DEFAULT_SCOPES, oauth2_config
from core.errors import BadRequest, ReconnectRequired
from core.vault import TokenRecord, TokenVault, generate_key

from tests.contract.providers import microsoft_env


def test_microsoft_connect_round_trip_reuses_oauth2_strategy(tmp_path):
    seen = []

    def token_endpoint(req: httpx.Request):
        seen.append((str(req.url), parse_qs(req.content.decode())))
        return httpx.Response(
            200, json={"access_token": "ms-at", "refresh_token": "ms-rt", "expires_in": 3599, "scope": "Mail.Read Files.Read"}
        )

    vault = TokenVault(str(tmp_path / "v.db"), key=generate_key())
    strategy = OAuth2Strategy(
        oauth2_config("cid", "sec", "http://x/cb"), vault, http=httpx.Client(transport=httpx.MockTransport(token_endpoint))
    )
    url = urlparse(strategy.start_connect("alice"))
    q = parse_qs(url.query)
    assert url.netloc == "login.microsoftonline.com" and url.path.endswith("/oauth2/v2.0/authorize")
    assert q["scope"] == [" ".join(DEFAULT_SCOPES)] and q["code_challenge_method"] == ["S256"]
    assert not any("ReadWrite" in s or "Send" in s for s in DEFAULT_SCOPES)  # read-only default

    strategy.complete_connect(q["state"][0], "the-code")
    assert seen[0][0].endswith("/oauth2/v2.0/token") and seen[0][1]["code_verifier"]
    assert vault.get("alice", "microsoft").refresh_token == "ms-rt"


def test_microsoft_tenant_is_configurable():
    cfg = oauth2_config("c", "s", "http://x/cb", ms_tenant="contoso.onmicrosoft.com")
    assert "contoso.onmicrosoft.com" in cfg.authorize_url


def test_download_redirect_does_not_leak_bearer_token(tmp_path):
    env = microsoft_env(tmp_path)
    assert env.files.read("file1").content == b"hello world"
    assert env.mock.download_auth_headers == [None]  # cross-origin download got no Authorization


@pytest.mark.parametrize("forged", ["https://evil.test/v1.0/me/messages", "http://graph.microsoft.com/v1.0/x", "/v1.0/me/messages", "https://graph.microsoft.com.evil.test/v1.0/x"])
def test_forged_page_token_is_rejected_before_sending(tmp_path, forged):
    env = microsoft_env(tmp_path)
    before = len(env.mock.requests)
    for call in (lambda: env.files.list(page_token=forged), lambda: env.mail.search("", page_token=forged)):
        with pytest.raises(BadRequest, match="page token"):
            call()
    assert len(env.mock.requests) == before


def test_search_query_cannot_break_out_of_search_phrase(tmp_path):
    env = microsoft_env(tmp_path)
    env.mail.search('x" OR from:ceo')
    sent = env.mock.requests[-1].url.params["$search"]
    assert sent.count('"') == 2


def test_interaction_required_means_reconnect(tmp_path):
    env = microsoft_env(tmp_path)
    env.vault.put("alice", "microsoft", TokenRecord("old", "rt", 1.0))

    def deny(req):
        return httpx.Response(400, json={"error": "interaction_required"})

    env.strategy.http = httpx.Client(transport=httpx.MockTransport(deny))
    with pytest.raises(ReconnectRequired, match="Microsoft token expired or was revoked"):
        env.files.list()
