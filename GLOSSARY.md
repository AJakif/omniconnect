# OmniConnect

An open-source, self-hosted service that lets a SaaS backend connect its end users' Google and Microsoft accounts once and then act on them through one unified API.

## Language

**Connection**:
One end user's authorization of one provider account, identified by a stable provider identifier. Mail and file access are grants on the Connection, not separate Connections.
_Avoid_: Link, account, mailbox, integration

**Connection ID**:
The opaque, randomly generated identifier of a Connection. It is never derived from the provider account's email or ID.
_Avoid_: Account ID, mailbox ID

**Mailbox**:
The mail capability of a Connection. It is not a separate object with its own identity.
_Avoid_: Mail account, inbox

**End user**:
The person in the SaaS app who authorizes a Connection. Each Connection belongs to exactly one tenant and end user for its whole life.
_Avoid_: User, customer

**Legacy default Connection**:
The Connection migrated from a 0.1.0 single-slot credential. Calls that omit a Connection ID resolve only to it, never to another Connection.
_Avoid_: Default account, primary account

**Disconnect**:
Removal of a Connection and its stored credentials, which always succeeds locally. Provider-side revocation is a separate, best-effort outcome reported alongside it.
_Avoid_: Unlink, revoke (revoke means only the provider-side step)

**Stable account ID**:
The provider's immutable identifier for an account (Google `sub`; Microsoft `oid`+`tid` for work accounts, `sub` for personal). It decides whether two authorizations are the same account. Email is display-only.
_Avoid_: Email as identity, account email

**Grant**:
A capability a Connection holds, such as mail or files. Adding a Grant extends the existing Connection.
_Avoid_: Scope (a provider-level term), permission

**Add**:
A connect intent that authorizes an account as a Connection. If the account is already a Connection of this end user, it behaves as a Reconnect.
_Avoid_: Link, new connection

**Reconnect**:
A connect intent that re-authorizes an existing Connection, optionally adding Grants, keeping its Connection ID.
_Avoid_: Reauthorize, refresh

**Identity mismatch**:
The outcome when a Reconnect authorizes a different account than the Connection's. The original Connection is left untouched.
_Avoid_: Wrong account

**Needs reconnect**:
The state of a Connection whose account identity or credentials can't be verified, such as an unverifiable migrated legacy credential. It resolves only through Reconnect.
_Avoid_: Broken, expired

## Mail lookup

**Lookup**:
A strict, exact-address query on one Connection's Mailbox over a bounded date window. It is distinct from free-text search, which keeps its loose semantics.
_Avoid_: Search (search means free-text), query

**Match**:
A message whose sender, or any direct To recipient, equals the customer address. Comparison is case-insensitive on the full address, and ignores display names, Cc, Bcc, aliases and domains.
_Avoid_: Hit, result

**Lookup window**:
The required, half-open UTC range `[since, until)` of a Lookup, capped at an operator-configurable maximum (provisionally 90 days). Invalid windows are rejected, never clamped.
_Avoid_: Date filter, range

**Coverage**:
Whether a Lookup provably examined the whole Lookup window: `complete` or `partial`, with a machine-readable reason when partial. An empty `complete` result means no Match in the window; anything unproven is `partial`.
_Avoid_: Completeness, status

## Connecting

**Connect session**:
A single-use, server-minted, browser-bound handshake that carries the connect intent (Add or Reconnect), target Connection and requested Grants. The browser and widget never choose these.
_Avoid_: Connect link, OAuth state
