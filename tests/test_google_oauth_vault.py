import sqlite3
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from core.auth.oauth2 import AuthError, OAuth2Strategy
from core.connectors import get_connector
from core.connectors.google import DEFAULT_SCOPES, oauth2_config
from core.vault import TokenCorrupted, TokenNotFound, TokenVault, VaultError, generate_key


def fake_google(requests: list):
    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        requests.append(form)
        if form["code"] == ["good-code"] and form.get("code_verifier"):
            return httpx.Response(
                200,
                json={
                    "access_token": "ya29.fake",
                    "refresh_token": "1//refresh",
                    "expires_in": 3600,
                    "scope": " ".join(DEFAULT_SCOPES),
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(400, json={"error": "invalid_grant"})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def setup(tmp_path):
    db = str(tmp_path / "vault.db")
    vault = TokenVault(db, key=generate_key())
    seen: list = []
    strategy = OAuth2Strategy(oauth2_config("cid", "secret", "http://localhost/cb"), vault, http=fake_google(seen))
    return strategy, vault, db, seen


def connect(strategy, user="alice"):
    url = strategy.start_connect(user)
    state = parse_qs(urlparse(url).query)["state"][0]
    return url, state


def test_connect_round_trip_stores_token(setup):
    strategy, vault, _, seen = setup
    url, state = connect(strategy)
    q = parse_qs(urlparse(url).query)
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert not any("gmail.send" in s or "gmail.modify" in s for s in q["scope"][0].split())

    strategy.complete_connect(state, "good-code")

    token = vault.get("alice", "google")
    assert token.access_token == "ya29.fake" and token.refresh_token == "1//refresh"
    assert not token.is_expired()
    assert seen[0]["code_verifier"]


def test_token_not_plaintext_at_rest(setup):
    strategy, _, db, _ = setup
    strategy.complete_connect(connect(strategy)[1], "good-code")
    raw = sqlite3.connect(db).execute("SELECT ciphertext FROM tokens").fetchone()[0]
    assert b"ya29.fake" not in raw and b"1//refresh" not in raw


def test_tampered_row_fails_to_decrypt(setup):
    strategy, vault, db, _ = setup
    strategy.complete_connect(connect(strategy)[1], "good-code")
    conn = sqlite3.connect(db)
    ct = bytearray(conn.execute("SELECT ciphertext FROM tokens").fetchone()[0])
    ct[-5] ^= 0x01
    conn.execute("UPDATE tokens SET ciphertext=?", (bytes(ct),))
    conn.commit()
    with pytest.raises(TokenCorrupted):
        vault.get("alice", "google")


def test_ciphertext_moved_to_another_user_is_rejected(setup):
    strategy, vault, db, _ = setup
    strategy.complete_connect(connect(strategy)[1], "good-code")
    conn = sqlite3.connect(db)
    conn.execute("UPDATE tokens SET end_user='mallory'")
    conn.commit()
    with pytest.raises(TokenCorrupted):
        vault.get("mallory", "google")


def test_wrong_key_cannot_read(setup):
    strategy, _, db, _ = setup
    strategy.complete_connect(connect(strategy)[1], "good-code")
    with pytest.raises(TokenCorrupted):
        TokenVault(db, key=generate_key()).get("alice", "google")


def test_state_is_single_use_and_unknown_state_rejected(setup):
    strategy, _, _, _ = setup
    _, state = connect(strategy)
    strategy.complete_connect(state, "good-code")
    with pytest.raises(AuthError):
        strategy.complete_connect(state, "good-code")
    with pytest.raises(AuthError):
        strategy.complete_connect("forged", "good-code")


def test_expired_state_rejected(setup, monkeypatch):
    strategy, _, _, _ = setup
    _, state = connect(strategy)
    real = time.time()
    monkeypatch.setattr(time, "time", lambda: real + 3600)
    with pytest.raises(AuthError):
        strategy.complete_connect(state, "good-code")


def test_provider_rejection_gives_clear_error_and_stores_nothing(setup):
    strategy, vault, _, _ = setup
    with pytest.raises(AuthError, match="invalid_grant"):
        strategy.complete_connect(connect(strategy)[1], "bad-code")
    with pytest.raises(TokenNotFound):
        vault.get("alice", "google")


def test_tokens_isolated_per_user_and_tenant(setup):
    strategy, vault, _, _ = setup
    strategy.complete_connect(connect(strategy, "alice")[1], "good-code")
    with pytest.raises(TokenNotFound):
        vault.get("bob", "google")
    with pytest.raises(TokenNotFound):
        vault.get("alice", "google", tenant="other")


def test_vault_requires_key(monkeypatch):
    monkeypatch.delenv("OMNICONNECT_ENCRYPTION_KEY", raising=False)
    with pytest.raises(VaultError, match="encryption key"):
        TokenVault()


def test_google_registered_with_manifest():
    assert get_connector("google").manifest["auth"] == "oauth2"
