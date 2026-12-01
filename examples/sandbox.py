"""Sandbox: try the connect widget end to end with NO real Google/Microsoft account.

    python examples/sandbox.py        # then open http://localhost:8765/demo

It runs the real OmniConnect app, but outbound provider calls go to an in-process fake and the
"Google consent screen" is a local stand-in. Used to verify the widget in a real browser.
"""

import dataclasses
import html
import sys
from pathlib import Path
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi.responses import HTMLResponse, RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.api.app import create_app  # noqa: E402
from core.service import ProviderCredentials, Settings  # noqa: E402
from core.vault import generate_key  # noqa: E402
from tests.conftest import API_KEY, World  # noqa: E402

PORT = 8765
BASE = f"http://localhost:{PORT}"


def build():
    settings = Settings(
        api_key=API_KEY,
        encryption_key=generate_key(),
        providers={"google": ProviderCredentials("sandbox-id", "sandbox-secret")},
        db_path=":memory:",
        public_url=BASE,
        post_connect_url=f"{BASE}/demo/done",
    )
    app = create_app(settings, http=httpx.Client(transport=httpx.MockTransport(World())))
    svc = app.state.svc
    strat = svc.strategy("google")
    strat.config = dataclasses.replace(strat.config, authorize_url=f"{BASE}/fake-google/authorize")

    @app.get("/fake-google/authorize", include_in_schema=False)
    def fake_consent(redirect_uri: str, state: str):
        # A real provider shows a consent screen; the sandbox approves instantly.
        return RedirectResponse(f"{redirect_uri}?{urlencode({'code': 'sandbox-code', 'state': state})}")

    @app.get("/demo", response_class=HTMLResponse, include_in_schema=False)
    def demo():
        # YOUR backend does this part (with the SDK): create a session for the logged-in user.
        connect_url = svc.create_connect_session("google", "demo-user")["connect_url"]
        return f"""<!doctype html><meta charset="utf-8"><title>Throwaway host page</title>
<h1>My app</h1>
<p>Status: {"connected" if svc.is_connected("google", "demo-user") else "not connected"}</p>
<script type="module" src="{BASE}/widget/omniconnect-connect.js"></script>
<omniconnect-connect id="w" connect-url="{html.escape(connect_url)}" label="Connect Google"></omniconnect-connect>"""

    @app.get("/demo/done", response_class=HTMLResponse, include_in_schema=False)
    def done():
        state = "connected" if svc.is_connected("google", "demo-user") else "not connected"
        return f'<!doctype html><meta charset="utf-8"><title>Done</title><h1 id="r">{state}</h1><a href="/demo">back</a>'

    return app


if __name__ == "__main__":
    uvicorn.run(build(), host="127.0.0.1", port=PORT, log_level="warning")
