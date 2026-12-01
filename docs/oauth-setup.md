# Register an OAuth app (step by step)

OmniConnect connects to Google and Microsoft on behalf of your users, so each provider needs an
OAuth app that you own. This takes about 10 minutes per provider and costs nothing.

You will end up with a **client ID** and **client secret** for each provider, which go into `.env`.

| | Google | Microsoft |
|---|---|---|
| Console | [console.cloud.google.com](https://console.cloud.google.com) | [entra.microsoft.com](https://entra.microsoft.com) |
| Redirect URI | `http://localhost:8080/v1/connect/google/callback` | `http://localhost:8080/v1/connect/microsoft/callback` |
| Scopes OmniConnect asks for | `drive.readonly`, `gmail.readonly`, `openid`, `email` | `Files.Read`, `Mail.Read`, `offline_access` |
| `.env` keys | `OMNICONNECT_GOOGLE_CLIENT_ID` / `_SECRET` | `OMNICONNECT_MICROSOFT_CLIENT_ID` / `_SECRET` |

If you deploy somewhere other than your laptop, replace `http://localhost:8080` with your public
`https` URL everywhere below (and set `OMNICONNECT_PUBLIC_URL` to match).

> Google steps were performed and verified end to end against a real Google account (connect,
> Gmail and Drive reads, token refresh, revoke). The Microsoft steps follow Microsoft's documented
> flow but have **not** been run against a real tenant yet.

---

## Google

### 1. Create a project

Use a dedicated project so you do not change the consent screen of an app you already run.

1. Open <https://console.cloud.google.com/projectcreate>.
2. **Project name**: `omniconnect-dev` (any name works). Leave *Organization* as is. Click **Create**.
3. Make sure the project picker at the top shows your new project. Every link below includes
   `?project=<your-project-id>`; replace it if your project ID differs.

### 2. Enable the two APIs

1. Open <https://console.cloud.google.com/apis/library/gmail.googleapis.com> and click **Enable**.
2. Open <https://console.cloud.google.com/apis/library/drive.googleapis.com> and click **Enable**.

Wait until each page switches to the API's overview or metrics page. Skipping this gives
`accessNotConfigured` errors later.

### 3. Configure the consent screen (Google Auth Platform)

1. Open <https://console.cloud.google.com/auth/overview> and click **Get started**.
2. **App information**: app name `OmniConnect Dev`; user support email: your Google account. **Next**.
3. **Audience**: choose **External**. **Next**.
   (*Internal* only exists for Google Workspace organisations.)
4. **Contact information**: your email. **Next**.
5. **Finish**: tick *I agree to the Google API Services: User Data Policy*, **Continue**, then **Create**.

### 4. Add yourself as a test user

An External app starts in **Testing** mode, and only listed test users can connect.

1. Open **Audience** in the left menu.
2. Under **Test users** click **Add users**, enter the Google account you will connect, and press Enter.
3. Click **Save** and check that the page now says `1 user (1 test, 0 other)`.
   If it still says 0, the save did not go through; repeat it.

### 5. Create the OAuth client

1. Open <https://console.cloud.google.com/auth/clients/create>.
2. **Application type**: *Web application*. **Name**: `omniconnect-local`.
3. Under **Authorized redirect URIs** click **Add URI** and paste exactly:
   `http://localhost:8080/v1/connect/google/callback`
   (Leave *Authorized JavaScript origins* empty. OmniConnect does the exchange on the server.)
4. Click **Create**.
5. A dialog shows the **Client ID** and **Client secret**. **Copy the secret now**: Google will
   not show it again (you would have to create a new one).

### 6. Put the credentials in `.env`

```bash
python scripts/init_env.py        # skip if .env already exists
```

Edit `.env`:

```ini
OMNICONNECT_GOOGLE_CLIENT_ID=1234567890-abc....apps.googleusercontent.com
OMNICONNECT_GOOGLE_CLIENT_SECRET=GOCSPX-....
```

`.env` is git-ignored. Never commit it or paste the secret into chat, issues or screenshots.

### 7. Start OmniConnect and test it

```bash
docker compose up -d --build
export OMNICONNECT_API_KEY=$(grep ^OMNICONNECT_API_KEY= .env | cut -d= -f2)
pip install ./sdk/python
python examples/smoke_test.py google alice
```

The first run prints a connect URL. Open it in a browser and go through Google's screens:

1. **Choose an account**: pick the test user from step 4.
2. **Google hasn't verified this app**: expected for a Testing-mode app that you own. Click **Continue**.
3. **Sign in to OmniConnect Dev**: shares your email. **Continue**.
4. **OmniConnect Dev wants access to your Google Account**: it lists *view your email messages and
   settings* and *see and download all your Google Drive files*. Both are read-only. Tick them
   and **Continue**.
5. Your browser lands on `{"connected":true,"provider":"google"}` (or on `OMNICONNECT_POST_CONNECT_URL`).

Run the smoke test again; you should see `PASS` for each step.

### What a good result looks like

```
PASS  mail.search: 3 messages
PASS  mail.read: body_text=yes
PASS  files.list: 5 entries
PASS  mail pagination: token present
All steps passed.
```

### Revoking

`oc.disconnect("google", "alice")` revokes the grant at Google and deletes the stored token. You can
also remove access at <https://myaccount.google.com/connections>.

---

## Microsoft

You need a Microsoft Entra tenant. A work or school account already has one. With only a personal
Microsoft account you must first create a free tenant (for example through the
[Microsoft 365 Developer Program](https://developer.microsoft.com/microsoft-365/dev-program) or a
free Azure account). That sign-up is yours to do; OmniConnect cannot do it for you.

### 1. Register the app

1. Open <https://entra.microsoft.com> and sign in.
2. **Entra ID** > **App registrations** > **New registration**.
3. **Name**: `OmniConnect Dev`.
4. **Supported account types**: *Accounts in any organizational directory and personal Microsoft
   accounts*. This matches OmniConnect's default `common` endpoint.
   If you pick *single tenant* instead, set `OMNICONNECT_MICROSOFT_TENANT=<your tenant id>` in `.env`.
5. **Redirect URI**: platform **Web**, value `http://localhost:8080/v1/connect/microsoft/callback`.
6. Click **Register**.

### 2. Add read-only permissions

1. Open **API permissions** > **Add a permission** > **Microsoft Graph** > **Delegated permissions**.
2. Add `Files.Read`, `Mail.Read` and `offline_access` (`User.Read` is added by default; you can keep it).
3. You do not need admin consent for these for personal accounts or for users in most tenants.
   If your tenant requires it, click **Grant admin consent**.

### 3. Create a client secret

1. Open **Certificates & secrets** > **New client secret**, give it a description and an expiry.
2. Copy the **Value** immediately (not the *Secret ID*). It is hidden after you leave the page.

### 4. Configure and test

On the app's **Overview** page copy the **Application (client) ID**, then in `.env`:

```ini
OMNICONNECT_MICROSOFT_CLIENT_ID=<application (client) id>
OMNICONNECT_MICROSOFT_CLIENT_SECRET=<secret Value>
```

Restart (`docker compose up -d`) and run `python examples/smoke_test.py microsoft alice`; open the
connect URL, sign in, and accept the `Mail.Read` / `Files.Read` prompt.

Microsoft has no token-revocation endpoint, so `disconnect()` deletes the local token only. The
user can remove the grant at <https://account.live.com/consent/Manage> (personal accounts) or
<https://myapps.microsoft.com> (work or school).

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Google: **Error 403: access_denied** ("has not completed the Google verification process") | The account is not a test user. Add it under **Audience > Test users** (Google step 4). |
| Google: **Error 400: redirect_uri_mismatch** | The redirect URI in the client differs from `OMNICONNECT_PUBLIC_URL` + `/v1/connect/google/callback`, character for character (scheme, port, no trailing slash). Fix the client; changes can take a few minutes. |
| `auth_failed ... (invalid_client)` | Wrong client ID or secret in `.env`, or the secret was copied with a trailing space. Recreate the secret and restart the container. |
| `auth_failed ... (invalid_grant)` | The code was already used or expired. Start the connect flow again. |
| `forbidden` / `accessNotConfigured` | The Gmail or Drive API is not enabled in the project (Google step 2). |
| `reconnect_required` after about a week (Google) | Refresh tokens of apps in **Testing** mode expire after 7 days. Reconnect, or publish the app (this needs Google verification for sensitive scopes). Fine for development. |
| `Connect session does not belong to this browser` | The connect URL was opened in a different browser than the one that started it, or cookies are blocked. Open it again in one browser. |
| `Connect session is invalid, expired or already used` | Connect URLs are single use and valid for 10 minutes. Create a new one. |
| `unauthorized` | Missing or wrong `OMNICONNECT_API_KEY`. |
| Container exits at start | The message names the missing setting (for example a weak API key, no provider configured, or an `http://` public URL that is not localhost). |
| Windows: `compose up --build` fails with `--allow=fs.read` | Run `docker build -t omniconnect:0.1 .` first, then `docker compose up -d`. |

## Going to production

- Use an `https` public URL and register it as the redirect URI.
- Keep the app in Testing for internal use, or submit for verification before letting arbitrary
  users connect. Gmail and Drive read scopes are *sensitive/restricted* and require Google's review.
- Use your platform's secret store for `.env` values, back up `OMNICONNECT_ENCRYPTION_KEY`, and
  read [SECURITY.md](../SECURITY.md).
