"""Browser-facing connect flow: sessions, CSRF binding cookie, and the widget asset."""

import httpx
import pytest
from fastapi.testclient import TestClient

from core.api.app import create_app
from tests.conftest import H, NOAUTH, callback_in_browser, connect_flow, start_in_browser


def err(r):
    return r.json()["error"]


def new_browser(settings, world, **overrides):
    for k, v in overrides.items():
        setattr(settings, k, v)
    return TestClient(create_app(settings, http=httpx.Client(transport=httpx.MockTransport(world))))


def test_connect_session_response_shape_and_no_api_key_leak(client):
    r = client.post("/v1/connect/google", json={"end_user": "alice"}).json()
    assert r["session_token"].startswith("ocs_") and r["expires_in"] == 600
    assert r["connect_url"] == f"http://testserver/v1/connect/start?session={r['session_token']}"
    assert H["Authorization"].split()[1] not in str(r)


def test_session_is_single_use(client):
    url = client.post("/v1/connect/google", json={"end_user": "alice"}).json()["connect_url"]
    assert client.get(url, follow_redirects=False, headers=NOAUTH).status_code == 302
    again = client.get(url, follow_redirects=False, headers=NOAUTH)
    assert again.status_code == 400 and err(again)["code"] == "bad_request"


def test_bogus_session_rejected(client):
    r = client.get("/v1/connect/start", params={"session": "ocs_" + "x" * 40}, headers=NOAUTH)
    assert r.status_code == 400
    assert client.get("/v1/connect/start", headers=NOAUTH).status_code == 400  # missing param


def test_start_requires_no_api_key_but_creating_a_session_does(client):
    assert client.post("/v1/connect/google", json={"end_user": "a"}, headers=NOAUTH).status_code == 401


def test_binding_cookie_flags_http(client):
    url = client.post("/v1/connect/google", json={"end_user": "alice"}).json()["connect_url"]
    cookie = client.get(url, follow_redirects=False, headers=NOAUTH).headers["set-cookie"].lower()
    assert "oc_connect=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert "path=/v1/connect" in cookie and "max-age=600" in cookie and "secure" not in cookie


def test_binding_cookie_secure_when_public_url_is_https(settings, world):
    with new_browser(settings, world, public_url="https://oc.example") as c:
        c.headers.update(H)
        url = c.post("/v1/connect/google", json={"end_user": "alice"}).json()["connect_url"]
        assert url.startswith("https://oc.example/")
        assert "secure" in c.get("/v1/connect/start", params={"session": url.split("=")[1]}, headers=NOAUTH,
                                 follow_redirects=False).headers["set-cookie"].lower()


def test_login_csrf_victim_browser_cannot_complete_attackers_flow(settings, world):
    """Attacker starts a flow for THEIR end_user, then tricks a victim into approving it.
    The victim's browser lacks the binding cookie, so the callback must refuse."""
    with new_browser(settings, world) as backend, new_browser(settings, world) as attacker_b, \
         new_browser(settings, world) as victim_b:
        backend.headers.update(H)
        # all three share the same server state via the same DB file
        url = backend.post("/v1/connect/google", json={"end_user": "attacker-user"}).json()["connect_url"]
        state = start_in_browser(attacker_b, url)

        r = callback_in_browser(victim_b, "google", state, code="victims-code")
        assert r.status_code == 400 and err(r)["code"] == "auth_failed" and "browser" in err(r)["message"]
        assert backend.get("/v1/connections/google", params={"end_user": "attacker-user"}).json()["connected"] is False

        # state was consumed by the failed attempt: the attacker cannot retry it either
        assert callback_in_browser(attacker_b, "google", state).status_code == 400


def test_legit_browser_completes_and_cookie_is_cleared_on_redirect(settings, world):
    settings.post_connect_url = "https://app.example/done"
    with new_browser(settings, world) as c:
        c.headers.update(H)
        r = connect_flow(c)
        assert r.status_code == 303 and "connected=true" in r.headers["location"]
        assert "oc_connect" in r.headers["set-cookie"] and "max-age=0" in r.headers["set-cookie"].lower()
        assert c.get("/v1/connections/google", params={"end_user": "alice"}).json()["connected"] is True


def test_start_errors_redirect_to_post_connect_url(settings, world):
    settings.post_connect_url = "https://app.example/done"
    with new_browser(settings, world) as c:
        r = c.get("/v1/connect/start", params={"session": "ocs_" + "y" * 40}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "https://app.example/done?error=bad_request"


def test_widget_served_publicly_and_unbranded(client):
    r = client.get("/widget/omniconnect-connect.js", headers=NOAUTH)
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    js = r.text
    assert 'customElements.define("omniconnect-connect"' in js
    # white-label: nothing visual is rendered by us (no images, SVG, vendor text, links)
    for banned in ("<img", "<svg", "Powered by", "<a ", "http://", "https://omniconnect"):
        assert banned not in js.replace("https://YOUR-OMNICONNECT", "")


def test_widget_node_behaviour():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    script = Path(__file__).parent / "widget" / "widget_test.mjs"
    out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stdout + out.stderr
