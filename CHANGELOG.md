# Changelog

## 3.0.0 · Explainable alerts and safer operations

- Added historical alert-rule replay, incident explanations and delivery timelines.
- Added policy previews, restore rehearsals and stronger onboarding guidance.
- Added accessible dashboard controls and responsive setup links.
- Added migration coverage from the v2.5.0 schema.

## 2.5.0 · Reliable monitoring and clearer incident workflows

- Add a flapping simulation that recovers below the default incident threshold, with backend parity checks.
- Explain missing notification channels, quiet-hour deferrals and pending retries. Add a first-alert onboarding walkthrough.
- Extend the disposable deployment rehearsal with recovery delivery, worker restart and PostgreSQL backup restoration.

- Skip maintenance before scheduling, refill free slots on completion and bound probes against slow responses.
- Keep one incident across severity changes. Support minute-level local quiet hours, recovery summaries, longer retry windows and stable webhook IDs. Critical notifications now bypass quiet time by default.
- Select approved check types per monitor, tune latency thresholds and configure heartbeat tokens for jobs up to 31 days apart.
- Prioritize incidents on the dashboard, retain read-only results on transient errors and enable keyboard navigation in the demo.
- Choose light, dark or system appearance. During temporary refresh failures, screen readers can still read the last update and service results while editing stays disabled.
- Authenticate metrics, enforce HTTPS assistant URLs, forward Compose settings and pin image builds. Read the [upgrade checklist](OPERATIONS.md#version-250-checklist) before deploying.

## 2.4.0 · Docker quickstart, dashboard filters and alert simulator

- Set up a fresh Docker trial and verify a scheduled HTTP check with `python quickstart.py`.
- Filter the signed-in dashboard by service health and get setup guidance before the first sample.
- Preview HTTP failure, retry and recovery rules in the browser and copy a single monitor’s JSON configuration. The simulator uses synthetic checks and never changes a running instance.

## 2.3.0 · Recurring outage alerts

- Preview an outage threshold and its rolling window together on the dashboard. Copy the generated JSON into your existing configuration. The preview does not change live settings.
- A successful recorded retry clears the consecutive failure streak. Previous outages still count until they age out of the window. This behavior is unchanged.
- Recurring incident messages and opening notifications now include matching start times in UTC, oldest first. For thresholds above ten, the latest ten are shown. Continuous failures count once.

### Community feedback

Thanks to [u/Saver411](https://www.reddit.com/user/Saver411/) for suggesting that the threshold and evaluation window appear together and asking what a successful retry resets. Thanks to [u/Numerous_Act_5015](https://www.reddit.com/r/ShowYourApp/comments/1yu0q3u/comment/19upi6eu7pgdf/) for suggesting that alerts show each outage time so operators can see the spacing without searching logs.

### Upgrade

Upgrade the API and workers together. No schema migration or rule changes are required from v2.2.0. Existing alert and recovery settings still apply. See the [configuration guide](https://github.com/naninetha05/pulsewatch-monitoring/blob/v2.3.0/OPERATIONS.md#community-alert-rules).

Docker image `ghcr.io/naninetha05/pulsewatch-monitoring:v2.3.0`.

## 2.2.0 · Community alert rules

- Configure failure and recovery counts by monitor name. Schedule an optional 10–20 second confirmation check without holding a worker thread.
- Detect separate outages within a rolling window and matching failures across explicitly grouped endpoints. Brief failures remain in metric history.
- Added an independent watcher deployment recipe using the existing worker-aware readiness endpoint. Run it on a separate host to detect host loss.

Thanks to [Sergiu Beșliu](https://x.com/wyodeb_dev) for fast retries and three blips per hour, [Alex](https://x.com/alexunattended) for repeat and cross-endpoint detection, [Stellan](https://x.com/Stellan79) for checkout vs homepage priorities, and [Ox](https://x.com/deploywithox) for asking who watches the monitor.

Upgrade API and workers together. No schema changes. Rules are opt-in. See [configuration and watchdog setup](https://github.com/naninetha05/pulsewatch-monitoring/blob/v2.2.0/OPERATIONS.md#community-alert-rules).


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
