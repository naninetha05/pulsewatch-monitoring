# Changelog

## 2.1.0 · 2026-12-25

- Schedule failed checks at their configured interval and dispatch channels independently.
- Restore recovery notices for legacy repeat channels and require two healthy results in ratio mode.
- Reuse HTTP connections, prune failed deliveries and document WAL-safe backups.
- Require database, security and image checks before stable image publication.
- Rehearse historical upgrades on SQLite and PostgreSQL 16. Repair delivery references and index latest checks.
- Add shared request quotas, cross-process cache invalidation and a read-only retention preview.
- Validate Compose and Helm templates. Live Kubernetes and Render deployments remain unverified.

- Isolate probe failures, track worker health and record reasons and retry timing.
- Count mixed unhealthy samples together. HTTP defaults to 2xx. Review existing policies.
- Introduce explicit migrations, invalid sample quarantine and hourly summaries.
- Add account sessions, maintenance controls and notification diagnostics.
- Include supervised workers and migration steps in deployment templates.
- Back up data and follow [Operations](OPERATIONS.md) before upgrading.

## 2.0.0

- Require API credentials and add scoped users, TOTP, audit records and request quotas.
- Run concurrent leased checks with HTTP assertions, DNS, TCP, TLS, RDAP and heartbeat policies.
- Confirm failures twice by default. Add maintenance, notification delivery, reminders and escalation.
- Add report periods, latency charts, CSV, public status and an optional reliability assistant.
- Add migration tooling, Kubernetes and Render templates, CI and security checks.

Review the [upgrade procedure](OPERATIONS.md#upgrade-from-10) before installing.

## 1.0.0

First stable release with an HTTP worker, dashboard and incident recovery.
