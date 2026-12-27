# Operating PulseWatch 2

## SQLite backup and restore

SQLite uses write-ahead logging. Copying only the live .db file can omit committed
changes in its WAL. Run the SQLite online backup command from a private directory.
Check the source path first and choose a fresh destination on a volume with enough space.

```sh
sqlite3 -readonly pulsewatch.db ".backup pulsewatch-before-upgrade.db"
sqlite3 -readonly pulsewatch-before-upgrade.db "PRAGMA integrity_check; PRAGMA foreign_key_check;"
```

Expect one ok and no foreign-key violations. Verify recent sample IDs, monitor
counts and account access on a restored copy. Protect the backup and encryption
key separately. A live snapshot omits later writes. For cutover, stop the API,
workers and other writers before the final snapshot. Restore into an empty
directory with no stale WAL or SHM sidecars, point the matching version and
original configuration at that file and check readiness before resuming traffic.
For PostgreSQL use a verified pg_dump and rehearse pg_restore into a fresh database.

## Upgrade from 1.0 or 2.0

Stop all workers and the API. Back up the database and existing .env. Test
the backup on a separate instance. Install the new requirements. Set a long,
random PULSEWATCH_API_KEY, generate PULSEWATCH_ENCRYPTION_KEY with
`python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"`
and keep it private. Set PULSEWATCH_DATABASE_URL to the existing database.
Run `python -m alembic upgrade head` once before restarting any processes.
Keep the original encryption key. Allow space for a copy of the metrics table and
a full history scan. The migration rebuilds SQLite tables, adds hourly summaries
and moves invalid latencies outside 0–600000 ms into `quarantined_metrics`.
Check `SELECT COUNT(*) FROM quarantined_metrics`, verify counts against the backup,
and run `python -m alembic check`. Inspect the archive privately and retain it for
reconciliation. Never stamp an unverified schema or run mixed versions.
With Compose, stop the old API and workers, run `docker compose build migrate`
and use `docker compose run --rm migrate`
against the original volume. Avoid resetting POSTGRES_PASSWORD on an existing
volume without also updating PostgreSQL. Restore the backup, original configuration and matching code to roll back.

Use a TLS reverse proxy, restricted network access and private secret storage.
The worker and API need matching database and encryption settings. Keep clocks
synchronized. Loss of the encryption key prevents TOTP and channel decryption.

To correct a bad sample while writers are stopped, first back up the database.
Run `python -m app.sample_admin --monitor 1 --sample 42 --backup sample-42.json --confirm`
with the actual IDs and a new private file. This removes one sample, adjusts its
hourly total and records an audit entry. Existing incident and delivery history
stays intact. The next public request checks the updated revision.

## Accounts

Protected routes accept X-API-Key or a bearer session. Without configured credentials they reject requests.
The bootstrap key is an admin. POST /api/v1/admin/users with
`{"name":"ops","role":"admin","totp":true}` returns a key and optional TOTP
seed once. Enroll the seed in an authenticator and test access before removing
the bootstrap key from the environment. POST /api/v1/session with X-API-Key and X-OTP to
exchange one code for a session. Send Authorization with the Bearer token and
DELETE /api/v1/session to sign out. PULSEWATCH_SESSION_MINUTES defaults to 30.
The browser keeps the session in memory. PATCH /api/v1/admin/users/{id} changes
role or expires_at (Unix seconds, null removes expiry). POST the same path with
/rotate appended to issue a replacement key and invalidate sessions.
Use a separate account for automated clients. List accounts with GET on
the same route and revoke with DELETE /api/v1/admin/users/{id}. Rotate
by creating a replacement before revocation. The server stores key digests.

Viewers can read private reporting and monitors, including URLs. Editors
can also submit results and manage monitors and windows. Admins manage users,
inspect recent successful management changes at /api/v1/admin/audit and
use the optional assistant. PULSEWATCH_RATE_LIMIT defaults to 120 protected
requests per minute per key per process. The independent failed-login and public
limits default to 20 and 60 per IP per minute. Only accept forwarded client IPs
from trusted reverse proxies. Set Uvicorn's FORWARDED_ALLOW_IPS to the explicit proxy addresses. For multiple API processes, set PULSEWATCH_SHARED_LIMITS=true on every replica
(enabled by the Helm chart). This uses one atomic database counter per hashed
bucket and UTC minute, adds a write per request and persists the failed-login
total. Use max rather than sum across replicas for that shared counter.
Keep clocks synchronized and rate limit abusive traffic at the gateway.
A valid OTP is consumed when a shared quota is charged even if a later operation fails.
The public endpoint revalidates an ETag and checks the committed database
revision before using cached results. Time-only transitions still follow the TTL.

Run `python -m app.worker --preview-retention` to count eligible rows without
deleting data or starting a worker. Counts may change before the next cleanup.
Upgrade shared_05 restores the delivery due index and enforces both references.
Orphaned deliveries retain their old IDs in original_monitor or original_channel
and are excluded from retries. Removing a channel clears its live reference.
Rehearse both historical tags with `python verify_upgrades.py` after fetching tags.
The database matrix runs these checks in fresh databases on PostgreSQL 16 too.
The 3.13 PostgreSQL job benchmarks one million samples and a 300k-row deletion.
[PostgreSQL 16 baseline](https://github.com/naninetha05/pulsewatch-monitoring/actions/runs/51780838843/job/160079680265)
at d305548 (50 monitors, 20 warm requests each) measured 2095 ms and 2089 ms
median for 7-day and 30-day dashboards, 4.2 ms for cached public status and
0.182 seconds for deletion. These numbers are runner-specific. Revision latest_06
replaces the single monitor index with (monitor_id, id) for descending sample
lookups. Allow extra disk space and a maintenance window for index creation.
The CI image job uses an isolated TLS receiver and the lint job tests local
STARTTLS with PW_TEST_SMTP=1. Neither requires production provider credentials.

The dashboard shell, docs, /health, /ready and aggregate /metrics are public. The metrics endpoint includes failed authentication counts, channel IDs and delivery error classes. Restrict it to the monitoring network at the ingress.

## Worker policies

Only approve destinations you operate. Never store credentials in URLs.
The local policy file maps exact normalized monitor URLs to operator-controlled
checks. Use `python -m app.worker --policy policy.json`. Keep that file private.

```json
{
  "https://example.org/health":{"kind":"http","keyword":"ready","expected":200,"timeout":5,"retries":1},
  "https://example.org/query":{"method":"POST","headers":{"Content-Type":"application/json"},"body":"{}"},
  "https://example.org:8443/":{"kind":"tcp"},
  "https://example.org/dns":{"kind":"dns"},
  "https://example.org/cert":{"kind":"tls","days":21},
  "https://rdap.verisign.com/com/v1/domain/example.com":{"kind":"domain","days":30},
  "https://example.org/nightly":{"kind":"heartbeat"}
}
```

TCP and TLS use the host and port. DNS defaults to A. Set `"record_type":"AAAA"` for IPv6
and `expected_answer` to require an address. For HTTP, specify either
`"expected":200` or `"accepted":["200-299",301]`. Review policies before upgrading.
Set `"accepted":["100-499"]` to retain the old reachability behavior.
Reported latency covers the final attempt. Total elapsed time and attempts are separate. TLS validates
the chain and checks expiry. Domain checks use an explicit RDAP endpoint or
`"bootstrap":true` with the monitored domain as host. Bootstrap contacts IANA and
the selected HTTPS registry. RDAP needs a valid expiration event. A heartbeat expects successful external samples
at /api/v1/monitors/{id}/metrics, for example
`{"status_code":200,"latency_ms":10}`. After two intervals without success
the worker emits failures. HTTP keyword matching scans up to 1 MiB of raw
identity content. Use POST only for safe repeatable operations. Each attempt
has an operation timeout, not an overall deadline. Do not configure multiple
monitors for the same URL if POST calls have side effects.

Workers use PULSEWATCH_CONCURRENCY threads (default 8) and database claims.
Checks have 120-second leases. A stalled probe may be retried elsewhere after
expiry. A superseded worker cannot commit its result. Use PostgreSQL for
multiple workers, and identical policies. Scheduling resumes after completion.
PULSEWATCH_RETENTION_DAYS defaults to 100 for samples and timeline events,
pruned daily at a whole UTC hour boundary with resolved alerts and completed deliveries. Set
PULSEWATCH_AUDIT_RETENTION_DAYS independently (default 100). Metric ingestion
does not create management audit rows. /alerts and /events support limit and offset.

## Detecting a stopped worker

Run `python -m app.worker --healthcheck` in the worker container. Set
PULSEWATCH_REQUIRE_WORKER=true for /ready to require a recent worker. Compose
enables this by default. The default timeout is 60 seconds. Scrape /metrics
from an independent Prometheus host every 15 seconds, load [alert rules](deploy/alerts.yml)
and route them through an independently operated receiver. Test by stopping
the worker in staging. A stopped worker cannot send its own alert.
Three intervals without a sample trigger a warning on the next stale scan.
Exclude targets without periodic data or set a matching check interval.

## Rehearse an incident locally

Use an **isolated, disposable instance with notification delivery disabled**.
Follow the [local setup](README.md#start-locally) in a fresh checkout with a new SQLite database
and a private local `.env`. Start only the API on `127.0.0.1:8000`. Leave the
worker stopped, configure no channels and keep the default thresholds.
Skip `demo.py` so the timeline starts empty.

In a second terminal, use the same virtual environment and repository root.
This submits three synthetic samples directly to a new monitor. It makes no
probe requests to the target.

```sh
python - <<'PY'
from uuid import uuid4

import httpx

from app.config import settings

name = f"Checkout drill {uuid4().hex[:6]}"
with httpx.Client(
    base_url="http://127.0.0.1:8000/api/v1/",
    headers={"X-API-Key": settings.api_key},
    trust_env=False,
) as api:
    monitor = api.post("monitors", json={"name": name, "target_url": "https://example.org"})
    mid = monitor.raise_for_status().json()["id"]
    print(name)
    for code in (503, 503, 200):
        api.post(
            f"monitors/{mid}/metrics", json={"status_code": code, "latency_ms": 25}
        ).raise_for_status()
PY
```

The first 503 counts as one failure. The second opens a critical incident.
The 200 at 25 ms closes it. Sign in to the [local dashboard](http://127.0.0.1:8000/),
select **Refresh** and find the printed monitor name in **Incident timeline**.
Expect `critical closed` above `critical opened`, with no open incident for
that monitor. Stop the API when you are done.

## Incidents and notification channels

PULSEWATCH_CONFIRMATIONS defaults to 2 consecutive unhealthy samples at any
severity. The worst severity wins. PULSEWATCH_FAILURE_THRESHOLD=3 and
PULSEWATCH_FAILURE_WINDOW=5 also open on three unhealthy checks in a full
five-sample window ending in failure. The threshold defaults to 0 (disabled).
PULSEWATCH_RECOVERY_CONFIRMATIONS controls consecutive healthy results. Ratio mode requires at least two to prevent flapping. PULSEWATCH_ALERT_LATENCY_MS defaults
to 1000. Without ratio mode the default recovery takes one healthy sample. Run a worker even for external
senders to deliver notifications. No providers are configured initially.

Save only the destinations you need in a protected channels.json.

```json
[
 {"kind":"webhook","url":"https://example.org/hook","quiet_start":22,"quiet_end":6,"repeat_minutes":30},
 {"kind":"slack","url":"https://hooks.slack.com/services/REPLACE"},
 {"kind":"discord","url":"https://discord.com/api/webhooks/REPLACE"},
 {"kind":"telegram","token":"REPLACE","chat_id":"REPLACE"},
 {"kind":"email","host":"smtp.example.org","port":465,"username":"ops","password":"REPLACE","sender":"ops@example.org","recipient":"oncall@example.org","escalate_minutes":15}
]
```

Use `Get-Content channels.json -Raw | python -m app.notify` in PowerShell
or `python -m app.notify < channels.json` in a POSIX shell after migration.
Assign stable unique channel names with the name field. Existing queued deliveries
are retained. Drain pending work before removing a destination. Set min_severity to
critical to suppress warnings. SMTP supports implicit TLS or starttls=true with port 587.
`python -m app.notify --test` sends a real message to every configured destination,
including during quiet hours. Inspect GET /api/v1/admin/deliveries?failed=true.
PULSEWATCH_DELIVERY_MAX_ATTEMPTS defaults to 5. Failed rows remain for inspection until the configured retention period expires. Up to eight destinations run concurrently per worker. Jobs for one destination run sequentially within each worker.
Migration reliability_04 uses sent_at=0 as an unknown historical delivery time
for legacy reminders of active incidents. A pending escalation-only channel is
suppressed on recovery. For legacy channels with both escalation and repeat enabled,
v2 cannot distinguish a queued escalation from a sent repeat. Those channels
receive recovery to avoid missing a resolution.
The database stores encrypted settings. Secure or remove the plaintext file.
Email uses SMTP over TLS. Webhooks receive a JSON text field. Quiet hours are
integer UTC hours with exclusive end. Equal hours disable quiet time.
Escalation channels receive delayed notices and recovery after successful delivery. Recovery cancels
queued reminders and undelivered opening notices. Delivery failures retry
with backoff up to one hour. Duplicates are possible during transport failures.

## Reporting and sharing

Use /api/v1/report?days=7 for a weekly summary or /api/v1/report.csv?days=7
for a download. GET /api/v1/events returns 100 transitions by default.
POST /api/v1/monitors/{id}/maintenance accepts start and end as UTC Unix
seconds plus a note. The maximum duration defaults to seven days
(PULSEWATCH_MAINTENANCE_MAX_DAYS). List with GET /api/v1/maintenance and
PATCH or DELETE /api/v1/maintenance/{window_id}. Public snapshots can lag by
PULSEWATCH_PUBLIC_CACHE_SECONDS (default 10). External samples submitted during active maintenance remain in raw history but are excluded from uptime, charts and confirmation streaks. Editing a window never rewrites older samples. Set PULSEWATCH_PUBLIC_IDS to a
JSON list such as [1,3] and PULSEWATCH_BRAND to your organization name.
Share /status through your own HTTPS domain. Public names, maintenance notes
and incident history must contain no secrets. Remove IDs before deleting monitors.

The optional admin assistant sends a question, service names, weekly aggregates
and up to 50 incident events to a configured chat completions endpoint.
Set PULSEWATCH_AI_URL to its complete trusted HTTPS endpoint, PULSEWATCH_AI_MODEL
and optionally PULSEWATCH_AI_TOKEN. POST /api/v1/ai accepts a question field.
Review suggestions independently. No external AI calls occur by default.

## Kubernetes

Provision PostgreSQL first and stop older writers before upgrading.
Pre-create a Secret named pulsewatch with PULSEWATCH_DATABASE_URL,
PULSEWATCH_API_KEY and PULSEWATCH_ENCRYPTION_KEY. Build the reviewed image and
supply the exact digest via IMAGE. The chart targets v2.3.0. Until that image is published, explicitly supply a locally built image accessible to the cluster.
The pre-install and pre-upgrade Job uses the same Secret and image.

```sh
kubectl create secret generic pulsewatch-policy --from-file=policy.json
helm upgrade --install pulsewatch charts/pulsewatch --set-string image="$IMAGE" --set policySecret=pulsewatch-policy
```

The ClusterIP service exposes port 8000. Configure ingress, TLS, resources and
backups. Restart workers after policy edits. Check worker liveness separately.

## Render

Review costs before provisioning. This Blueprint creates a new PostgreSQL database.
An existing SQLite disk will not be imported. Preserve the original disk and
backups and rehearse a separate transfer before switching traffic. Supply the
same Fernet key for both services and PULSEWATCH_POLICY_JSON for the worker
(use {} for external senders only). The web service runs migrations before deploy.
The worker waits up to five minutes for the schema. Configure notification channels
from a trusted shell using the same database and encryption key. Verify a real
staging probe and test destination before relying on either environment.

## Community alert rules

Set the same environment variable on the API and all workers, then restart them. Keys match exact monitor names. Update rules when renaming or replacing monitors. Example for a shell or Compose .env file:

```sh
PULSEWATCH_ALERT_RULES='{"Checkout":{"confirmations":2,"retry_seconds":15,"episodes":3,"window_seconds":3600,"group":"store"},"Payments":{"group":"store","episodes":2},"Homepage":{"confirmations":3,"recovery":2}}'
```

- Failure and recovery counts accept 1–10. Unset counts inherit global settings. Global ratio rules still apply independently and require at least two healthy samples to recover.
- After the first down result, the scheduler advances the next check to 10–20 seconds if shorter than the normal interval. Subsequent failures resume normal scheduling. This applies to active checks after any internal probe retries. Use zero internal retries to record each attempt separately.
### Preview a recurring outage rule

In the dashboard, open **Preview a recurring outage rule** with edit access. Enter the exact monitor name, the number of separate outages and the rolling window in seconds. For three outages in one hour the preview shows:

```json
{"Checkout":{"episodes":3,"window_seconds":3600}}
```

Merge the fields into the existing monitor entry in `PULSEWATCH_ALERT_RULES`. Keep other entries and settings. Restart the API and workers with identical values. The preview runs locally and never reads or changes the deployed rules.

A healthy recorded retry resets the consecutive failure streak. It **does not erase earlier outages**. For example, 503s at 09:05, 09:22 and 09:48 with healthy samples in between qualify. Three consecutive 503s count as one outage, although a separate consecutive or ratio rule can already have opened an incident.

A recurring opening notification includes the matching start times, oldest first. For thresholds above ten it shows the latest ten starts. The example below uses UTC.

```text
Recurring http failure (503): 3 outages in 3600s. Starts (UTC): 2026-12-01 09:05:00, 2026-12-01 09:22:00, 2026-12-01 09:48:00
```

An existing open incident does not trigger another opening notification. Group-only matches do not imply separate outages on one monitor.

- Episodes (2–100) count down transitions after an up sample or at the beginning of history. A continuous outage counts once. The rolling window defaults to 3600 seconds (10–86400). Match by probe kind and status code, including code 0 for connection failures. Retain raw samples for the full window.
- A matching down sample on another enabled URL in the same group within the receiving rule's window can open an incident on the receiving monitor immediately. Only group related services. Maintenance samples are excluded. Check history remains available via GET /api/v1/monitors/{id}/metrics even without an alert.

### Watch the monitor from a separate host

On host A set PULSEWATCH_REQUIRE_WORKER=true. On independent host B use a separate PulseWatch database, worker and notification channel. Add a monitor named Watch-A with a 60-second interval pointing at A's HTTPS readiness URL. Use this policy on B, replacing the example with the same actual URL:

```json
{"https://a.example.org/ready":{"kind":"http","expected":200,"timeout":5,"retries":0}}
```

Set PULSEWATCH_ALERT_RULES='{"Watch-A":{"confirmations":3,"retry_seconds":15}}' on B's API and worker. Start B's worker with --policy policy.json. No API key is needed for /ready. Restrict access to B at your proxy. Test on staging by stopping A's worker beyond the worker timeout, observing HTTP 503 and three failures on B, then restarting A and verifying recovery. Test a host outage separately. Shared infrastructure can still fail together. One live worker suffices for readiness.
