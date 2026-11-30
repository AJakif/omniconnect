# OmniConnect

Open-source, unified connector platform for Google Drive, Gmail, Microsoft Teams,
Outlook, OneDrive, Slack, Discord and more — with an AI-agent (MCP) layer built in.

One connection, three ways to use it: connect an app once, then use its data through
a unified API, as AI agent tools (MCP), or as synced, searchable data.

## Architecture

```
Exposure layer:     Python/TS SDK | REST API | MCP server
Capability layer:    FileStore | MailBox | ChatChannel | Calendar
Adapters:            GDrive | Gmail | OneDrive | Outlook | Teams | Slack | Discord | ...
Provider core:       OAuth2 | bot_token | api_key strategies
Cross-cutting:       token vault, retries/rate limits, pagination, webhooks/sync, logging
```

Every connector is a self-describing plugin (manifest + adapter), not a hardcoded
integration — adding a new service should not require changing core code.

## Status

Early scaffolding. See `project_docs/` (local, untracked) for the full product plan
and roadmap.

## License

Apache 2.0 — see [LICENSE](LICENSE).
