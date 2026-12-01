# Security

OmniConnect holds end users' Google and Microsoft credentials, so it is built to fail closed.
To report a vulnerability, open a private security advisory on GitHub rather than a public issue.

## Trust boundaries

| Party | Trusted with | Credential |
|---|---|---|
| Your backend | all API calls | `OMNICONNECT_API_KEY` (24+ chars, constant-time compared) |
| End user's browser | starting/finishing one connect flow | single-use connect session + browser-binding cookie |
| Google / Microsoft | issuing tokens | OAuth2 + PKCE; tokens stored encrypted |
| OmniConnect operator | the vault file and `OMNICONNECT_ENCRYPTION_KEY` | keep these apart (see below) |

The API key is never given to a browser. The widget receives only a connect URL that works once
and expires after 10 minutes.

## What is enforced

- **Tokens at rest**: Fernet (AES-128-CBC + HMAC-SHA256) per row. Tampering fails authentication, and
  a ciphertext moved to another user/connector is rejected because the owner is inside the payload.
  The OAuth `state` and PKCE verifier are stored encrypted, with hashed keys.
- **Key rotation**: `OMNICONNECT_ENCRYPTION_KEY` accepts `new,old`; the first key encrypts, all decrypt.
  Rows move to the new key the next time they are written (every refresh or reconnect).
- **Least privilege**: default scopes are read-only (`drive.readonly`, `gmail.readonly`, `Files.Read`,
  `Mail.Read`). API callers cannot choose scopes.
- **OAuth flow**: authorization code + PKCE (S256), single-use expiring `state`, and a
  HttpOnly/SameSite=Lax cookie that binds the flow to the browser that started it. This blocks
  *login-CSRF / account-linking*, where an attacker tricks a victim into approving a flow that was
  started for the attacker's own `end_user`.
- **Fail-closed config**: the server will not start without a strong API key, a valid encryption key,
  at least one provider, and (unless localhost) an `https` public URL.
- **Redirects**: the post-connect redirect target is fixed in config and never taken from a request.
- **Outbound requests**: provider hosts are fixed. `raw()` accepts only relative paths (rejects
  schemes, `//`, backslashes, control characters, encoded and double-encoded `..`). Pagination URLs
  returned by Microsoft Graph are followed only if they stay on the Graph origin. IDs are
  percent-encoded as one path segment; the Drive folder id is validated before it enters a query;
  Graph `$search` input cannot break out of its quoted phrase. httpx drops the `Authorization`
  header on cross-origin redirects (tested with the OneDrive download redirect).
- **Refresh and retry**: refresh is serialised (8 concurrent calls with an expired token cause one
  refresh), a revoked grant deletes the local token and returns `reconnect_required`. Retries are
  bounded (3), honour `Retry-After` up to 30s, and never replay non-idempotent calls on 5xx.
- **Errors**: one contract; provider bodies, tokens and stack traces are never echoed.
- **HTTP hardening**: `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `nosniff`,
  `X-Frame-Options: DENY`, CSP `default-src 'none'`; `/docs` and `/openapi.json` are off unless
  `OMNICONNECT_ENABLE_DOCS=1`; the container runs `--no-access-log` because callback URLs carry
  one-time codes.
- **Container**: non-root (uid 10001), read-only root filesystem, all capabilities dropped,
  `no-new-privileges`, port bound to `127.0.0.1`.

## Findings from the v0.1 review

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | Connect flow was open to login-CSRF / account-linking (state not bound to a browser) | High | **Fixed** (binding cookie, all flows start at `/v1/connect/start`) |
| 2 | OAuth state held in process memory (breaks and replays across workers) | Medium | **Fixed** (shared encrypted one-time store) |
| 3 | Browser would need the API key to start a flow | High | **Fixed** (single-use connect sessions) |
| 4 | `raw()` could be bypassed with `%2e%2e` or control characters | Medium | **Fixed** |
| 5 | Forged pagination URL could make the bearer token go to another host | High | **Fixed** (origin check) |
| 6 | Interactive docs / schema exposed unauthenticated | Low | **Fixed** (off by default) |
| 7 | `Settings` repr could leak secrets into logs | Medium | **Fixed** |
| 8 | Access logs would record one-time OAuth codes in query strings | Medium | **Fixed** in the container (`--no-access-log`) |
| 9 | Provider `error` query value reflected into messages | Low | **Fixed** (sanitised) |
| 10 | No key rotation path; SQLite file mode not restricted | Medium | **Fixed** (multi-key; 0600 on POSIX) |
| 11 | `http://` public URL on a remote host would carry codes in clear text | Medium | **Fixed** (config refused) |

### Accepted / not addressed in v0.1

- **No rate limiting of the OmniConnect API itself.** Brute-forcing a 24+ character key is impractical,
  but put a reverse proxy with rate limiting in front for internet exposure.
- **A worker thread can block up to ~90 s** in retries against a throttled provider (bounded, configurable in code).
- **Reads are buffered in memory** up to 25 MB per call.
- **One API key = full access to all tenants and users.** Per-agent permissions arrive in v0.2.
- **Raw passthrough can call any endpoint the granted scopes allow.** With the default read-only scopes
  that means read-only; if you request broader scopes, `raw()` inherits them. It sits behind the API key.
- **Microsoft has no token-revocation endpoint**, so revoke deletes the local token only; the grant
  remains until the user removes it in their Microsoft account.
- **Secrets in environment variables** are visible to anyone who can inspect the container. Use your
  platform's secret store for production.
- The vault key and the DB file should not live in the same backup.
- `pip-audit` on the installed runtime dependencies reported nothing at review time (its only hits were the
  `pip` installer itself). It is not wired into CI yet, so re-run it before each release.
