# Quickstart: from `docker compose up` to `mail.search()`

You need Docker, Python 3.9+, and an OAuth app at Google and/or Microsoft (step 2).
Everything runs locally; nothing is sent to an OmniConnect-hosted service.

## 1. Start the server (about a minute)

```bash
git clone https://github.com/AJakif/omniconnect && cd omniconnect
python scripts/init_env.py      # writes .env with a generated API key + encryption key
```

## 2. Register an OAuth app (one-time, about 10 minutes)

**Full click-by-click guide with troubleshooting: [oauth-setup.md](oauth-setup.md).** Short version:

Use redirect URI `http://localhost:8080/v1/connect/<provider>/callback`.

**Google** (console.cloud.google.com)
1. APIs & Services, then enable the *Gmail API* and *Google Drive API*.
2. OAuth consent screen: External; add yourself as a *test user*.
3. Credentials, then *Create OAuth client ID*, type *Web application*, and add the redirect URI
   `http://localhost:8080/v1/connect/google/callback`.
4. Put the client id and secret in `.env` as `OMNICONNECT_GOOGLE_CLIENT_ID` / `_SECRET`.

**Microsoft** (entra.microsoft.com)
1. App registrations, then *New registration*. Platform *Web*, redirect URI
   `http://localhost:8080/v1/connect/microsoft/callback`.
2. API permissions, then Microsoft Graph, then *Delegated*: `Files.Read`, `Mail.Read`, `offline_access`.
3. Certificates & secrets, then create a client secret.
4. Put the application (client) id and secret in `.env` as `OMNICONNECT_MICROSOFT_CLIENT_ID` / `_SECRET`.

Default scopes are **read-only**. Anything more is opt-in.

```bash
docker compose up -d --build
curl localhost:8080/healthz      # {"status":"ok"}
```

Verify your setup against the real provider (read-only, prints counts only):

```bash
export OMNICONNECT_API_KEY=...   # from .env
python examples/smoke_test.py google alice
```

## 3. Install the SDK and connect an account

```bash
pip install ./sdk/python
```

```python
import os
from omniconnect import OmniConnect

oc = OmniConnect("http://localhost:8080", api_key=os.environ["OMNICONNECT_API_KEY"])
print(oc.connect_url("google", end_user="alice"))   # open this in a browser and approve
```

After you approve, the callback stores the encrypted token and shows `{"connected": true, ...}`.

## 4. Call it

```python
mail = oc.mail("google", "alice")
for m in mail.search("invoice").items:
    print(m.date, m.sender, m.subject)
```

Switch to Outlook by replacing `"google"` with `"microsoft"`. Nothing else changes.

```python
files = oc.files("microsoft", "alice")
first = files.list().items[0]
print(first.name, first.size)
```

### Or with curl

```bash
KEY=...   # OMNICONNECT_API_KEY from .env
curl -s "localhost:8080/v1/google/messages?end_user=alice&q=invoice" -H "Authorization: Bearer $KEY"
```

## Errors you will meet

Every error has the same shape: `{"error": {"code", "message", "provider"?, "retry_after"?}}`.

| code | meaning | what to do |
|---|---|---|
| `not_connected` | this user never connected the provider | send them to `connect_url()` |
| `reconnect_required` | the grant expired or was revoked | send them through connect again |
| `rate_limited` | provider throttling (`retry_after` seconds) | back off |
| `unauthorized` | wrong or missing OmniConnect API key | check `OMNICONNECT_API_KEY` |
| `forbidden` | the account lacks permission or scope | reconnect with broader scopes |

## Operating notes

- **Back up `OMNICONNECT_ENCRYPTION_KEY`.** Without it stored tokens cannot be decrypted and users must reconnect.
- The port is bound to `127.0.0.1`. Put a TLS reverse proxy in front before exposing it, and set
  `OMNICONNECT_PUBLIC_URL` to the public https URL (and register that redirect URI).
- Data lives in the `omniconnect-data` Docker volume (`/data/omniconnect.db`).
- Disconnect a user: `oc.disconnect("google", "alice")` revokes at the provider where supported and deletes the token.
- On Windows, if `docker compose up --build` complains about `--allow=fs.read`, run `docker build -t omniconnect:0.1 .`
  first and then `docker compose up -d`.
