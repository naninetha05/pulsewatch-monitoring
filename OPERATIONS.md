# Operating PulseWatch

## v3 development features

Set `PULSEWATCH_ALLOW_PRIVATE_NOTIFY=true` only when notification providers are
intentionally hosted on a trusted private network. It is disabled by default.
The API keeps running when a saved channel is rejected, so the operator can
correct the channel from the dashboard. ICMP checks in the container require
the host to permit the `ping` capability.

### Explain an alert

Back up the database before applying migration `explain_09`. Older events may
lack explanations. The authenticated dashboard shows the reason for new
transitions. Public pages omit these internal details.

Replay a monitor's last 1–7 days with its current rule, then vary confirmation,
recovery or recurrence settings. This reads stored checks without writing
incidents or contacting providers. The previous day supplies initial context.
The replay limits input to 60,000 rows including group peers and context,
and shows the latest 100 transitions. Missing samples, earlier incidents and
past policy changes can affect the result. It cannot recreate missed checks,
different retry schedules, stale alerts, quiet hours or provider delivery.

Admin delivery history retains the last 30 entries per delivery. A claim
without an outcome can mean the worker stopped after sending. Delivery is
at least once. Deduplicate webhook retries by delivery key. The same SMTP
Message-ID can still arrive twice. Acceptance does not prove inbox delivery.

### Before enabling a worker

Preview the monitor policy as an admin. Review the exact destination before
applying it to the worker. Preview does not grant access or verify reachability.
Check diagnostics for metrics authentication and external assistant exposure.
For SQLite, create a backup and choose Rehearse. Compare the temporary
restore counts with the expected snapshot. A successful rehearsal checks the
schema and foreign keys without replacing live data. Rehearse PostgreSQL
separately against a disposable database before any production restore.


### First-run health and safety

CI runs the one-command trial in a disposable checkout. To reproduce the recovery
drill, use a **fresh disposable checkout only**, run `python quickstart.py` and
then `python .github/compose_recovery.py --disposable`. This stops the trial
PostgreSQL service briefly. Do not run on a shared installation. The drill
checks that a lost connection makes readiness fail, liveness survives the
outage, old samples persist and a new scheduled check succeeds after restart.
The worker gets up to 90 seconds to report a new sample.

Use Docker Compose on a single host as the recommended starting point.
From a clean checkout, `python quickstart.py` sets up the stack and checks the
internal API. Keep the generated .env private. For an existing project preserve
the secrets and database, then use `docker compose up -d --wait` after reviewing
the upgrade instructions. Kubernetes and Render are advanced deployment paths.

Keep the default loopback binding for local use. For external deployments
terminate TLS at a trusted proxy and enable PULSEWATCH_REQUIRE_HTTPS=true.
Configure the ASGI server to trust forwarded schemes only from that proxy.
Verify HTTPS access before enabling enforcement. Plain HTTP requests are
rejected except /health and /ready. This setting does not issue or validate
the proxy certificate. HTTPS mode requires a Fernet key and an existing
administrator or a bootstrap key of at least 24 characters. The API checks
stored channel decryption at startup. Restore the original encryption key if
validation fails. Run Alembic before starting the API or worker.

Worker policies require exact targets. HTTP with custom headers or request
bodies, Docker inspection over HTTP, wildcard hosts and proxy URLs containing
credentials are rejected at startup. Review existing policies before upgrading.

The admin dashboard shows database connectivity, time since the last worker
heartbeat, active and overdue monitor leases and delivery counts. An overdue
lease expired more than one worker timeout ago on an approved, enabled monitor
outside maintenance. Missing leases and unapproved monitors are not counted.
Queued deliveries include delayed retries and deferred alerts. Use delivery
history for more detail. A failed refresh marks health unavailable.

Open Worker & alert delivery → Add or replace a destination. Choose a provider,
enter credentials, set routing and quiet hours, and review before saving.
Use Send test now separately to verify receipt. In the monitor list, focus a
row with Tab and use Left, Right, Home and End to inspect recent response times.


Back up the database before upgrading and run `alembic upgrade head` before
starting the new API and workers. The operations_08 migration adds optional
monitor groups, tags and the subscriber table.

### Advanced checks

Example worker policy entries (use the exact HTTP or HTTPS URL in the monitor).

```json
{
  "https://socket.example.org/feed": {"kind":"websocket"},
  "https://inspect.example.org/containers/store/json": {"kind":"docker"},
  "https://example.org/health": {
    "json_path_equals":{"$.services[0].ready":true},
    "proxy":"socks5://proxy.internal:1080"
  }
}
```

HTTP and HTTPS designate WS and WSS respectively for WebSocket checks.
The check validates the HTTP 101 upgrade and accept key only.
Docker expects the Engine inspect JSON from a restricted read-only proxy.
Allow only the specific inspect endpoint and preferably return only State.
Never expose the daemon or mount its control socket into PulseWatch.
Stopped, paused, restarting or unhealthy containers fail the check.

HTTP probes accept an explicit trusted http:// or socks5:// proxy in private
worker policy. Restart workers after changes. Proxy credentials belong in
private configuration only. Nested assertions use dot keys and zero-based
array indexes up to 32 segments. Missing paths and unequal scalar types
fail. Wildcards and filters are unsupported. Existing json_equals uses literal keys.

### Managing monitors

Use Groups, tags and bulk changes to filter and select up to 500 monitors.
Pausing resolves active incidents. Tag changes replace the whole list.
Admins can export monitor definitions as JSON under Worker & alert delivery.
Store the file securely because URLs may contain secrets. Import creates
up to 500 new definitions per operation. Duplicate names cancel the import.
IDs, credentials, heartbeat tokens, policies, samples and history do not
transfer. Set target approvals and reissue heartbeat tokens separately.

Maintenance supports up to 52 occurrences at fixed intervals of 1 to 365
days. Pick the first local time. Later occurrences follow UTC, so daylight
saving changes may shift local times. Select a marked date on the calendar
to see details. Edit or delete each generated window individually.

### Notifications and email updates

Set PULSEWATCH_ENCRYPTION_KEY on API and workers before adding destinations.
Admins can create, test, replace and delete destinations under Worker &
alert delivery. Replacements need all credentials and quiet-hour settings
again. Pending sends use the updated destination. Do not repurpose a channel
for a different team. Reimporting channels.json reconciles the full list.

To enable subscriptions set PULSEWATCH_SUBSCRIPTION_CHANNEL to a named SMTP
destination on API and workers. Keep public page IDs identical on both.
Restart them. The configured recipient continues to receive normal alerts.
On a public page choose Email updates, subscribe or unsubscribe, enter an
address and submit. Paste the emailed confirmation code within 15 minutes
and submit again. Confirmed addresses are encrypted. The worker emails
new public incident events in batches of up to 20. These updates run separately
from operator quiet hours. Delivery can repeat after a crash. Disabling or
removing a page stops delivery but retains subscriptions. Do not reuse a
page slug for a different audience. Use the same status page to unsubscribe.


Set this in the API environment and restart all API replicas together.

```dotenv
PULSEWATCH_PUBLIC_PAGES='{"shop":{"brand":"Shop","ids":[1,2],"domain":"status.example.org"},"billing":{"brand":"Billing","ids":[3]}}'
```

Share /status/shop or /status/billing. Each page publishes selected monitor
names, availability, events and maintenance notes without login. Slugs are
public, never a form of access control. The original /status still uses
PULSEWATCH_PUBLIC_IDS. Remove references before deleting a monitor.

For an optional custom domain, point DNS at your HTTPS proxy, configure its
certificate and preserve the validated Host header. Reject unknown hosts
at the proxy. The mapped root redirects to the selected page. Keep the
admin dashboard on the original hostname. Subscribers can copy the RSS
link into a reader (/feeds for the default page or /feeds/shop for Shop).
Readers poll for updates. No subscriber addresses are stored.

For file-backed SQLite, set PULSEWATCH_BACKUP_DIR on the API to an existing
private absolute directory outside the web root. Use persistent storage.
Admins can create an online snapshot and stage a restore in the dashboard.
Restore writes a separate integrity-checked restored-*.db file. To switch,
stop all workers and API processes, preserve the old database and encryption
key, and set PULSEWATCH_DATABASE_URL to the restored file for every process.
Review pending deliveries before restarting workers to prevent duplicate
alerts. Rotate copies manually and keep encrypted off-site backups.
PostgreSQL still requires database-native backups.

Example entries for channels.json (use real secrets only in private files).
Send test can trigger a real PagerDuty incident.

```json
[
  {"kind":"teams","name":"support","url":"https://example.org/replace-with-teams-workflow"},
  {"kind":"pagerduty","name":"ops","token":"REPLACE_WITH_ROUTING_KEY"}
]
```

Admins can open Worker & alert delivery → Manage channels to edit severity
and reminder minutes. Save updates the encrypted database configuration.
Keep channels.json in sync before reimporting. Send test now immediately
contacts the saved destination, bypassing quiet hours (five tests per minute
across channels). Check actual receipt. Use the CLI below for credentials,
adding or removing destinations and quiet hours.

Use a TCP policy with an explicit target port and either
`{"kind":"tcp","tcp_protocol":"postgres"}` for a PostgreSQL SSL negotiation
response, or `{"kind":"tcp","tcp_protocol":"redis"}` for unauthenticated PING.
Neither runs a query or verifies login. Do not disable Redis authentication
to use this check. Use plain TCP checks for authenticated-only endpoints.

### Remote and Docker heartbeats

Create one heartbeat monitor per location or container. Generate a dedicated
token for each. On the sender set PW_PING_URL to the full HTTPS URL ending
in /api/v1/monitors/ID/ping and supply PW_HEARTBEAT_TOKEN via a protected
environment. Schedule one command per sender at the monitor interval.

```sh
python scripts/check_source.py --container checkout
python scripts/check_source.py --url https://store.example/health
```

Run the first on the Docker host with an existing authorized Docker CLI.
Never mount the Docker socket into PulseWatch. Containers without health
checks report process state only. Run the second at each remote site. Only
2xx responses count. Redirects are ignored. Exit 1 means the check or ping
failed. Missed heartbeats alert after the configured grace period, so an
offline sender and a failed target look alike. Locations report separately.

In HTTP worker policy entries, use `forbidden_keyword` for case-sensitive
UTF-8 text that indicates failure, or `content_sha256` for a trusted lowercase
SHA-256 digest of decoded response bytes. Use hashes for static files only.
Whitespace changes count. Both require bodies below 1 MiB raw and decoded.

## Version 2.5.0 checklist

1. Preserve your database, encryption key, policy, channels and environment. Stop writers and verify an independent restore. Use a migration rehearsal before cutover. Run `python -m alembic upgrade head` followed by `python -m alembic check`. Revision `trust_07` adds nullable fields and indexes. Existing monitors keep the worker policy and default thresholds. Do not mix worker and API versions.
2. Configure a random `PULSEWATCH_METRICS_TOKEN` of at least 24 characters on the API and send it as a Bearer token in Prometheus. Without a dedicated token, only the bootstrap X-API-Key works. Unauthenticated scrapes now return 401. Keep the endpoint private. The Render blueprint generates the token. Supply only the actual trusted proxy IPs or CIDRs as FORWARDED_ALLOW_IPS. Verify that two clients retain distinct rate limits.
3. Compose requires at least 24 characters for a configured bootstrap key. After creating and testing a permanent admin, remove the bootstrap key and recreate the API. Without a bootstrap key the Compose API checks for a current admin at startup. Keep a recovery path. The operator can set a new bootstrap key and restart the API.
4. Review the quiet-hour defaults below. Probe timeouts now cover all internal retries together. For scheduled probes, keep all workers on identical policies. Test one outage and one recovery with disposable receivers before relying on paging. Validate /ready, a recent worker heartbeat, overdue age and a real delivery separately.
5. Roll back with the matching old application, configuration and **restored backup**. Downgrading drops new settings. Never reset an existing volume for an upgrade.

### Optional versioned setup

On a fresh Python installation copy [the example](deploy/example.yaml) to a private `pulsewatch.yaml`. Set PULSEWATCH_CONFIG to its absolute path for the migration, API and worker. Keep credentials in the environment. Environment values take precedence over YAML. The trusted manifest can authorize outbound traffic.

```sh
python -m app.setup validate pulsewatch.yaml
python -m alembic upgrade head
python -m app.setup apply pulsewatch.yaml
```

Apply provisions monitors and encrypted channels once on an empty installation. Configure the encryption key before adding channels. Start the API and the worker as usual. The CLI policy file takes precedence over the manifest. Use the regular API and notification command for later edits.

After the tag is published, [deploy/compose.yaml](deploy/compose.yaml) is the image-only option. Save it in a fresh directory with a private .env containing POSTGRES_PASSWORD, PULSEWATCH_API_KEY, PULSEWATCH_ENCRYPTION_KEY and PULSEWATCH_POLICY_JSON. Run `docker compose -f compose.yaml up -d --wait`. The repository root Compose file continues to build from source and mounts PULSEWATCH_POLICY_FILE. The edge tag follows main. Only stable tag builds update latest.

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
Dashboard sign-ins for issued accounts over HTTPS use a Secure, HttpOnly, SameSite=Strict cookie. Cookie requests require the dashboard header and same-origin checks. Lock revokes the session. Bootstrap and local HTTP credentials stay in memory. PATCH /api/v1/admin/users/{id} changes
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
deleting data or starting a worker. cutoff_utc is the whole-hour sample boundary. Audit and session expiry have independent rules. Counts may change before the next cleanup.
Upgrade shared_05 restores the delivery due index and enforces both references.
Orphaned deliveries retain their old IDs in original_monitor or original_channel
and are excluded from retries. Removing a channel clears its live reference.
Rehearse all six historical tags with `python verify_upgrades.py` after fetching tags.
The database matrix runs these checks in fresh databases on PostgreSQL 16 too.
The 3.13 PostgreSQL job benchmarks one million samples and a 300k-row deletion.
Run `python benchmark.py` in a disposable environment to measure dashboard latency.
Run `python schedule_benchmark.py` for 200 ten-second monitors against loopback.
Timing varies with the database, network and machine. Revision latest_06
replaces the single monitor index with (monitor_id, id) for descending sample
lookups. Allow extra disk space and a maintenance window for index creation.
The CI image job uses an isolated TLS receiver and the lint job tests local
STARTTLS with PW_TEST_SMTP=1. Neither requires production provider credentials.

The dashboard shell, docs, /health and /ready are public. /metrics requires authentication. The metrics endpoint includes failed authentication counts, channel IDs and delivery error classes. Restrict it to the monitoring network at the ingress.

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
the worker emits failures by default. Use grace_seconds to override the extra interval.
The interval can range from 10 to 2678400 seconds and grace from 0 to 2678400 seconds.
For a daily cron job select heartbeat, use 86400 and allow a suitable grace period.
An admin can rotate a key via POST /api/v1/monitors/{id}/heartbeat-token.
Send that token as X-Heartbeat-Token to POST /api/v1/monitors/{id}/ping on success.
It cannot read or manage the monitor. Keep the token out of URLs. A changed URL or type invalidates the token.
A second missed sample can take another full interval, so consider a per-monitor confirmations rule of 1.

For two checks on the same URL configure a policy such as
`{"kind":"http","alternates":{"tls":{"kind":"tls","days":21}}}`.
Select the matching probe_kind on each monitor. Only the operator can approve types.
Set slow_ms on the monitor to override the global latency threshold. The approval indicator reflects the last worker inventory.
Host ICMP requires an installed ping executable with permission to send echo requests. The stock container does not install it.

HTTP keyword matching scans up to 1 MiB each of encoded and decoded data, including gzip and deflate.
Use `"json_equals":{"ready":true}` to require top-level scalar values in a complete JSON object below that limit.
For GET only, `"redirects":["https://example.org/health"]` allows exact destinations with at most five hops.
Headers and cookies are discarded on redirected requests. HTTPS downgrade is blocked.
Use POST only for safe repeatable operations. Each probe shares one total network deadline across retries. Do not configure multiple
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

Inspect pulsewatch_oldest_overdue_seconds as well as heartbeat freshness. Workers can ping an optional external HTTPS dead-man service through PULSEWATCH_WATCHDOG_URL every 30 seconds while scheduling lag is below worker_timeout. Configure the external service to notify on missing pings. The API can independently send PULSEWATCH_WORKER_ALERT_URL an HTTPS webhook when all worker heartbeats are stale, at most once per five minutes across replicas. This direct warning needs a working API, network and database. Use an outside observer for a whole-host failure.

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

### Rehearse with linux commands
A few linux commands to test monitor behavior in the app, 
it is **recommended** to refresh the page to see changes.
- **API key** 
    ```bash
    API_KEY=$(grep -E "^PULSEWATCH_API_KEY=" .env | cut -d '=' -f2-)
    ```
    *Most commands need API_KEY
- **Create Monitor**
    ```bash
    curl -X POST \
    -H "X-API-Key: ${API_KEY}" \
    -H "Content-Type: application/json" \
    -d '{
        "name": "Heartbeat-Test",
        "target_url": "https://heartbeat.pulsewatch",
        "probe_kind": "heartbeat",
        "interval_seconds": 60
    }' \
    "http://localhost:8000/api/v1/monitors"
    ```
    *Response is `HTTP 201` (Created) with JSON containing monitor ID

    *You can see a new monitor in the app `Waiting`

    *Monitor will go stale depending on Intervals and Grace

    *`"probe_kind": "heartbeat"` configures check type so that auto monitoring is off

- **Get List of Monitors (to find ID)**

    ```bash
    curl -H "X-API-Key: ${API_KEY}" "http://localhost:8000/api/v1/monitors" | jq
    ```

- **Send Successful Heartbeat (HTTP 200)**

    ```bash
    curl -X POST \
    -H "X-API-Key: ${API_KEY}" \
    -H "Content-Type: application/json" \
    -d '{"status_code":200,"latency_ms":0}' \
    "http://localhost:8000/api/v1/monitors/MONITOR_ID/metrics"
    ```

    *Replace `MONITOR_ID` with actual ID in url 

    *Response is `HTTP 201` (Created)

    *In app, specified monitor either changes to `Up` or stays `Up`

- **Send Failed Heartbeat (HTTP 503)**

    ```bash
    curl -X POST \
    -H "X-API-Key: ${API_KEY}" \
    -H "Content-Type: application/json" \
    -d '{"status_code":503,"latency_ms":0}' \
    "http://localhost:8000/api/v1/monitors/MONITOR_ID/metrics"
    ```

    *Replace `MONITOR_ID` with actual ID in url 

    *Response is `HTTP 201` (Created) - failure recorded

    *First 503 counts as one failure, a second one opens a critical incident
    and a code 200 will close the critical incident

## Incidents and notification channels

PULSEWATCH_CONFIRMATIONS defaults to 2 consecutive unhealthy samples at any
severity. The worst severity wins. PULSEWATCH_FAILURE_THRESHOLD=3 and
PULSEWATCH_FAILURE_WINDOW=5 also open on three unhealthy checks in a full
five-sample window ending in failure. The threshold defaults to 0 (disabled).
PULSEWATCH_RECOVERY_CONFIRMATIONS controls consecutive healthy results. Ratio mode requires at least two to prevent flapping. PULSEWATCH_ALERT_LATENCY_MS defaults
to 1000. Without ratio mode the default recovery takes one healthy sample. Run a worker even for external
senders to deliver notifications. No providers are configured initially.

Save only the destinations you need in a protected channels.json.

On the v3 development branch, ntfy uses the full HTTPS topic URL and
an optional bearer token. Use a private topic with access control.
Gotify requires the HTTPS message endpoint and an application token.
Use a separate named route per application when sharing a Gotify server.
Keep tokens out of URLs, screenshots and source control.

```json
[
 {"kind":"webhook","url":"https://example.org/hook","quiet_start":22,"quiet_end":6,"repeat_minutes":30},
 {"kind":"slack","url":"https://hooks.slack.com/services/REPLACE"},
 {"kind":"ntfy","url":"https://ntfy.example.org/ops","token":"REPLACE"},
 {"kind":"gotify","name":"operations","url":"https://gotify.example.org/message","token":"REPLACE"},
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
PULSEWATCH_DELIVERY_MAX_ATTEMPTS defaults to 50. Retry uses jittered backoff for up to 24 hours from first failure, with HTTP Retry-After guidance. A shorter configured attempt cap can stop retries earlier. Failed rows remain for inspection until the configured retention period expires. Up to eight destinations run concurrently per worker. Jobs for one destination run sequentially within each worker.
Migration reliability_04 uses sent_at=0 as an unknown historical delivery time
for legacy reminders of active incidents. A pending escalation-only channel is
suppressed on recovery. For legacy channels with both escalation and repeat enabled,
v2 cannot distinguish a queued escalation from a sent repeat. Those channels
receive recovery to avoid missing a resolution.
The database stores encrypted settings. Secure or remove the plaintext file.
Email uses SMTP over TLS. Webhooks receive a JSON text field. Delivery is at least once. A crash after acceptance and before database commit can cause a retry. Generic webhooks carry a stable Idempotency-Key per delivery attempt sequence. Receivers must deduplicate it. Other providers may still see duplicates.

quiet_start and quiet_end are hours. Add quiet_start_minute and quiet_end_minute for minute precision and quiet_timezone for an IANA zone such as Asia/Kolkata. UTC is the default. Start is inclusive, end exclusive. Equal times disable quiet time. Critical notifications bypass the window by default. Set critical_bypass to false to defer them. A deferred incident that recovers queues a summary. Escalation-only routes can still suppress short incidents. Changes of severity retain the incident ID and emit escalated or downgraded events.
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
supply the exact digest via IMAGE. The chart targets v3.0.0. Until that image is published, explicitly supply a locally built image accessible to the cluster.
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
