---
status: accepted
---
# Connection identity is the provider's stable account ID behind an opaque Connection ID

A Connection is one end user's authorization of one provider account. It is identified internally by the provider's immutable account identifier (Google `sub`; Microsoft `oid`+`tid`, or `sub` for personal accounts) and referenced externally by an opaque, random Connection ID. Email is display-only metadata because it can change and would leak PII into URLs and logs.

The vault stores one row per Connection, with display email and grants encrypted under the vault key. Uniqueness on (tenant, end user, provider, account) is enforced by an HMAC blind index of the stable account ID, so raw account identifiers are never stored in the clear.

## Considered Options

- Keep the 0.1.0 key `(tenant, end_user, provider)`: rejected because it allows only one mailbox per provider.
- Key or ID by email: rejected because it is mutable and PII.

## Consequences

- 0.1.0 vaults migrate in one transaction after a backup copy. Microsoft legacy credentials carry no identity scope, so unverifiable ones become `needs_reconnect` rather than guessed.
- New Microsoft consent adds identity scopes (`openid profile email`, `User.Read`).
