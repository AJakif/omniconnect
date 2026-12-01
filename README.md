# OmniConnect

Open-source, unified connector platform for Google Drive, Gmail, OneDrive and Outlook
(Teams, Slack, Discord and an AI-agent MCP layer are on the roadmap).

One connection, one set of calls: connect an app once, then use its data through a
unified API that behaves the same across Google and Microsoft.

```python
from omniconnect import OmniConnect

oc = OmniConnect("http://localhost:8080", api_key="...")
oc.connect_url("google", end_user="alice")            # user approves once
oc.mail("google", "alice").search("invoice")           # "microsoft" works identically
oc.files("microsoft", "alice").list()
```

## Quickstart

```bash
python scripts/init_env.py      # generates secrets into .env; add your OAuth client ids
docker compose up -d --build
pip install ./sdk/python
```

Full walkthrough: [docs/quickstart.md](docs/quickstart.md). Registering the Google/Microsoft OAuth app, step by step: [docs/oauth-setup.md](docs/oauth-setup.md).

## What v0.1 ships

- **Connect**: OAuth2 + PKCE for Google and Microsoft, encrypted token vault (Fernet, SQLite),
  automatic refresh, revoke, white-label embeddable connect widget.
- **Act**: `FileStore` (`list`, `read`) and `MailBox` (`search`, `read`) with identical behaviour
  on Drive/OneDrive and Gmail/Outlook, plus a raw passthrough for anything the unified API omits.
- **Developer experience**: REST API, Python SDK, one error shape with actionable messages
  (`Google token expired or was revoked, user must reconnect.`), `docker compose up` self-hosting.
- **Secure defaults**: read-only scopes, API-key auth, tokens never stored in plaintext, retries
  with capped backoff. See [SECURITY.md](SECURITY.md).

## Architecture

```
Exposure layer:     Python SDK | REST API                       (MCP server: v0.2)
Capability layer:   FileStore | MailBox                         (ChatChannel, Calendar later)
Adapters:           GDrive | Gmail | OneDrive | Outlook         (each a self-describing plugin)
Provider core:      OAuth2 (bot_token / api_key strategies planned)
Cross-cutting:      token vault, refresh, retries/rate limits, pagination, error contract
```

Every connector is a manifest plus adapter registered with `core.connectors.register`; adding a
service does not require touching core code.

## Development

```bash
pip install -e ".[dev]" -e sdk/python
pytest
```

## License

Apache 2.0, see [LICENSE](LICENSE).
