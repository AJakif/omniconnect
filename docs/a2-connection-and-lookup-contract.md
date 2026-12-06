# A2 — Connection and Lookup Contract (0.2.0-alpha)

Status: draft, from the grilling session. Terms are defined in [GLOSSARY.md](../GLOSSARY.md); the identity and storage decision is in [ADR 0001](adr/0001-connection-identity.md).
Provider behaviour (task A1) is verified live for personal Gmail only (section 12). Every statement about Google Workspace, Outlook.com and Microsoft 365 below is a design intent until A1 confirms it.

## 1. Connections

- A Connection is one end user's authorization of one provider account. Mail and files are Grants on it.
- Connection ID: opaque, random, `conn_`-prefixed. Never derived from email or provider IDs.
- Ownership is fixed at creation to one (tenant, end user). Uniqueness: (tenant, end user, provider, stable account ID).
- The same provider account authorized by two end users yields two independent Connections.
- Stable account ID: Google `sub`; Microsoft `oid`+`tid` (work) or `sub` (personal). Email is display-only.
- States: `active`, `needs_reconnect`.

### Ownership checks
Every Connection-targeted request carries `end_user` and `tenant`. The server verifies them against the Connection's owner. A mismatch returns `connection_not_found`. The API key remains instance-wide (see SECURITY.md); per-tenant keys are out of scope.

### Grants
Operations check the required Grant before any provider call. A missing Grant returns `grant_missing` with a Reconnect hint (`grants=["files"]`). Raw passthrough requires at least one Grant and is limited to the provider's host.

## 2. Connect flow

`POST /v1/connect/{provider}` body:

| Field | Values | Default |
|---|---|---|
| `end_user`, `tenant` | as today | — |
| `intent` | `add` \| `reconnect` | `add` |
| `connection_id` | required for `reconnect` | — |
| `grants` | subset of `mail`, `files` | `["mail"]` |

The intent, target and grants live in the connect session (server-minted, single-use, browser-bound). The widget and browser never choose them.

Callback outcomes:
- Add, account new: create a Connection.
- Add, account already linked for this end user: behaves as Reconnect of the existing Connection (idempotent).
- Reconnect, same account: refresh tokens in place, keep the Connection ID, union the Grants.
- Reconnect, different account: `identity_mismatch`. The original Connection is untouched. The two display emails are available only to the backend through an authenticated call, never in the redirect URL.

The post-connect redirect carries `connection_id` and `status=connected | identity_mismatch | error`. No emails in the URL.

Scopes: new Microsoft consent adds `openid profile email` and `User.Read` for identity only. Mail stays read-only. Files require a separate Reconnect with `grants=["files"]` (incremental consent).

## 3. Disconnect

`DELETE /v1/connections/{connection_id}`

- Local removal of the Connection and its credentials always happens first and never depends on the provider.
- Provider revocation is best-effort, reported separately:
  `{"local": "removed", "provider": "revoked" | "failed" | "not_supported"}`.
- Google revocation is opt-in per request (it can remove other grants the account gave this OAuth project). Microsoft is always `not_supported`.

## 4. Legacy callers and migration

- Legacy `/v1/{provider}/…` routes are unchanged. They resolve only to the legacy default Connection for (tenant, end user, provider), never to any other Connection.
- If that Connection is gone or `needs_reconnect`, the call fails with a clear error naming the Reconnect path. The system never picks another account.
- Reserved path names `google` and `microsoft` keep `/v1/connections/{provider}` working next to `/v1/connections/{connection_id}`.
- Migration: on startup, in one transaction, after copying the DB to `*.bak-0.1.0`; idempotent. Old rows stay until a later release.
  - Google legacy tokens: identity read from the ID token (`openid`/`email` were already requested).
  - Microsoft legacy tokens: try `GET /me` once. If it fails, create the Connection with unknown identity and `needs_reconnect`, keeping the encrypted tokens.
  - Grants of a migrated Connection come from the stored scopes (mail and/or files). Unknown scopes mean `needs_reconnect`.
- Message IDs from legacy routes and Connection routes are not interchangeable.

## 5. Vault storage

One row per Connection. Plain columns: Connection ID, tenant, end user, provider, status, legacy-default flag, timestamps. Encrypted under the vault key: token blob, display email, grants. Uniqueness uses an HMAC blind index of the stable account ID.

## 6. Lookup

`POST /v1/connections/{connection_id}/mail/lookup`

Request: `end_user`, `tenant`, `address`, `since`, `until`, optional `page_token`.

- Match: the message's sender address, or any direct To recipient address, equals `address`. Case-insensitive on the full address. Display names, Cc, Bcc, aliases and domains are ignored.
- Window: `since` and `until` required, UTC, half-open `[since, until)`. `until <= since` returns `invalid_window`. A window longer than the operator-configured maximum (provisionally 90 days) returns `window_too_large`. Never clamped.
- Correctness is judged client-side on fetched headers. Provider filters are only an optimisation.

Response:

```json
{
  "messages": [
    {"id": "…", "thread_id": "…", "subject": "…", "sender": "…",
     "to": ["…"], "date": "2026-11-20T09:15:00Z", "snippet": "…",
     "matched_on": ["sender"]}
  ],
  "coverage": "complete",
  "coverage_reason": null,
  "next_page_token": null
}
```

- `matched_on` is any non-empty subset of `sender` and `recipient`. `to` lists direct recipients only.
- Coverage is `complete` or `partial`. `complete` is allowed only when the adapter proved it examined the whole window. An empty `complete` result means no Match in the window.
- Reasons when `partial`: `provider_result_cap`, `page_limit`, `provider_search_incomplete`. Anything unproven defaults to `partial`.
- Each request is bounded: at most 5 provider list calls and 100 message-header fetches (operator-configurable, stated in the response). If the window is not exhausted, the response is `partial` with reason `page_limit` and a `next_page_token`.
  - Gmail (measured, section 12): list pages of 500 ids are honoured, so the 5 list calls are never the binding bound. The 100 header fetches are, because the list returns ids only and every candidate needs its headers verified. The Gmail list page size should be 500; the bounds stay at 5 / 100 until the Outlook measurements are in.
- `next_page_token` is opaque and bound to the same Connection, address and window. Replay against another Connection fails.
- If the provider can't filter exactly (A1 risk, notably Outlook.com recipient lookup), the adapter narrows by window plus the best coarse filter and verifies each candidate client-side. If it can't prove whole-window coverage it reports `partial` / `provider_search_incomplete`. An account type that can't meet this at all is a pilot blocker.

Reading: `GET /v1/connections/{connection_id}/mail/messages/{message_id}`. Outlook requests use `Prefer: IdType="ImmutableId"` so found messages still open later. Gmail IDs are already stable.

Free-text `MailBox.search` is unchanged.

## 7. Errors

Machine-readable `code`, a human `message`, and a `reconnect` hint where relevant. Never raw provider text.

| Code | HTTP |
|---|---|
| `connection_not_found` | 404 |
| `needs_reconnect` | 409 |
| `identity_mismatch` | 409 |
| `grant_missing` | 403 |
| `invalid_window` | 422 |
| `window_too_large` | 422 |
| `provider_unavailable` | 502 |

## 8. REST summary

| Route | Purpose |
|---|---|
| `GET /v1/connections?end_user&tenant` | List an end user's Connections (no tokens, display email only) |
| `DELETE /v1/connections/{connection_id}` | Disconnect |
| `POST /v1/connections/{connection_id}/mail/lookup` | Lookup |
| `GET /v1/connections/{connection_id}/mail/messages/{message_id}` | Read a message |
| Connection-targeted files and raw routes | Same pattern, gated by Grants |

## 9. Python SDK

- `client.connections.list(end_user)`
- `client.connection(connection_id, end_user).mail.lookup(address, since, until)` — one page.
- `client.connection(...).mail.lookup_all(...)` — client-side paging loop with a page cap. Coverage is `complete` only if every page was.
- Existing `client.mail(provider, end_user)` calls are unchanged. The SDK only wraps REST.

## 10. Privacy

OmniConnect never persists subjects, bodies, snippets or message content. Logs record only Connection ID, window, result count, coverage and latency; the customer address is hashed or omitted. A regression test searches logs and database files after a lookup for a sentinel subject and address.

## 11. Out of scope

Per-tenant API keys, Cc lookups, MCP, sync, webhooks, dashboard, additional connectors.

## 12. A1 live verification results

Probe: `scripts/a1_probe/` (throwaway, not product code). Seeded 615 controlled messages (15 edge cases, 600 bulk) and queried them with the read-only scope the product already requests.

### Status by account type

| Account type | Status |
|---|---|
| Personal Gmail | Verified 2026-12-06 (below) |
| Google Workspace | Not verified. Expected to match Gmail; `hd` claim marks it. No test account yet |
| Outlook.com | Not verified. Highest risk. Blocked on Microsoft app registration (Entra tenant) and an Outlook.com mailbox |
| Microsoft 365 work | Not verified. No work account |

### Personal Gmail

Identity (scopes `openid email gmail.readonly`, as the product requests):
- ID token carries `sub` (numeric string), `email`, `email_verified`. `hd` is absent for personal accounts. ADR 0001's Google stable account ID needs no new scopes.

Exact filtering. Gmail's server-side filter is a superset of the Match rule, never a subset:
- `{from:T to:T} after:<epoch> before:<epoch>` returned every expected Match (0 missing of 407), including upper-case sender and recipient and multi-recipient To.
- Not exact, so client-side verification is required:
  - A plus-address of the target (`user+tag@domain`) matches `from:` and `to:`. Gmail ignores the `+tag`; the Match rule does not.
  - `to:` also matches a Cc-only message.
  - `before:` is inclusive at the boundary second: a message dated exactly `until` was returned. The half-open window needs a client-side date check. `after:` is inclusive at `since`, and a message one second earlier was excluded.
- Not matched (good): similar domain, prefixed username, subdomain. No substring matching on full addresses.

Paging and caps:
- `maxResults=500` is honoured. A 716-id window came back in 2 pages. No result cap was hit; the ceiling above about 716 results per query is unmeasured.
- Paging ends cleanly (no `nextPageToken`), so `complete` is provable.
- `resultSizeEstimate` is unreliable (201 reported for a 411-result query). Never use it.
- The list returns ids only; headers need one fetch per candidate.

Consequence for Coverage: `provider_result_cap` and `provider_search_incomplete` were not triggered on personal Gmail. `page_limit` is the only partial reason expected there.

### Still open

- Outlook.com exact recipient and sender filtering, paging depth, real result caps, and whether extended-property seeding lands received messages. Pilot blocker if exact lookup cannot be proven.
- Microsoft 365 work and Google Workspace: all items above.
- Whether Microsoft legacy tokens can call `/me` with `Mail.Read` / `Files.Read` alone. Not testable until the Microsoft app exists; `probe.py identity` is ready to run.
