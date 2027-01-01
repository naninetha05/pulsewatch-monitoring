![PulseWatch — Self-hosted service monitoring](docs/banner.svg)

# PulseWatch

[![Stars](https://img.shields.io/github/stars/naninetha05/pulsewatch-monitoring?style=flat-square)](https://github.com/naninetha05/pulsewatch-monitoring/stargazers) [![Forks](https://img.shields.io/github/forks/naninetha05/pulsewatch-monitoring?style=flat-square)](https://github.com/naninetha05/pulsewatch-monitoring/forks) [![Stable release](https://img.shields.io/github/v/release/naninetha05/pulsewatch-monitoring?style=flat-square)](https://github.com/naninetha05/pulsewatch-monitoring/releases/latest) [![Contributors](https://img.shields.io/github/contributors/naninetha05/pulsewatch-monitoring?style=flat-square)](https://github.com/naninetha05/pulsewatch-monitoring/graphs/contributors) [![Coverage gate](https://img.shields.io/badge/CI_coverage_gate-90%25-086555?style=flat-square)](https://github.com/naninetha05/pulsewatch-monitoring/actions/workflows/ci.yml)

[First check with Docker](#first-check-with-docker) · [Project tour](https://naninetha05.github.io/pulsewatch-monitoring/start/) · [Watch the 30-second walkthrough](https://naninetha05.github.io/pulsewatch-monitoring/pulsewatch.mp4)

**[Try the live demo](https://naninetha05.github.io/pulsewatch-monitoring/)** · [Public status preview](https://naninetha05.github.io/pulsewatch-monitoring/#status) · [First issues](https://github.com/naninetha05/pulsewatch-monitoring/labels/good%20first%20issue) · [Discussions](https://github.com/naninetha05/pulsewatch-monitoring/discussions) · [Roadmap](ROADMAP.md)

**[Try the alert simulator](https://naninetha05.github.io/pulsewatch-monitoring/alerts.html)** to see whether one failed checkout, a sustained outage or three brief failures would open an incident. Adjust the retry delay and copy the rule for your own installation.

Choose a service, simulate an outage and restore it. The interactive preview runs
entirely in your browser with synthetic data and resets when you reload.
It never probes real websites or sends notifications.

Self-hosted service monitoring with a FastAPI dashboard, concurrent probes,
incident notifications and an optional public status page. Run it with SQLite
on one machine or share PostgreSQL across workers.

[CI](https://github.com/naninetha05/pulsewatch-monitoring/actions/workflows/ci.yml) ·
[Releases](https://github.com/naninetha05/pulsewatch-monitoring/releases) ·
[Operations guide](OPERATIONS.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)

[![Simulate an outage and restore Checkout API in the browser demo](docs/recovery.gif)](https://naninetha05.github.io/pulsewatch-monitoring/)

![Running dashboard with synthetic local monitors](docs/live-dashboard.png)

[Browser simulation screenshot](docs/dashboard.png) · [Sample public status page](https://naninetha05.github.io/pulsewatch-monitoring/#status)

## PulseWatch 3.0.0

A worker should keep checking your store even when another endpoint drips data or eight services enter maintenance. This build bounds probe time, excludes active maintenance before assigning work and reports overdue checks separately from process health.

- **Triage an outage.** Open the dashboard to see active incident IDs, confirmation progress, failed samples and estimated coverage. Edit, pause or resume a check from its row. Admins can inspect delivery attempts.
- **Monitor a scheduled job.** Select Heartbeat, choose the interval and grace period, approve the policy and rotate a dedicated ping token. The job never needs a management key.
- **Control interruptions.** Critical alerts bypass quiet hours by default. A deferred outage that ends during quiet time produces a recovery summary. Check your channel settings before upgrading.
- **Upgrade deliberately.** [Read the migration guide](OPERATIONS.md#version-250-checklist). Prometheus needs authentication. The [local Docker quickstart](#first-check-with-docker) builds this checkout. The image-only deployment requires a published tag.

## First check with Docker

### Recommended deployment · Docker Compose

From a fresh checkout with Docker running and Python 3.12 or 3.13 installed, run one command.

```sh
python quickstart.py
```

This generates private secrets, builds the image, runs migrations, starts PostgreSQL,
the API and a worker, and verifies an example monitor. It refuses to overwrite an
existing configuration. See the prerequisites and recovery instructions below.

#### Prerequisites and verification

Your first trial has three milestones. Confirm a scheduled check, configure a notification channel, then verify that an outage and recovery reach your destination. Follow [the first alert walkthrough](FIRST_ALERT.md). A green monitor alone does not confirm notifications.

For a fresh local trial, install Docker with Compose v2 supporting `up --wait` and Python 3.12 or 3.13.
Start Docker and use a clean shell with port 8000 available. No Python packages are needed on the host.

```sh
git clone https://github.com/naninetha05/pulsewatch-monitoring.git
cd pulsewatch-monitoring
python quickstart.py
```

On Windows you can use `py quickstart.py`. On Linux or macOS use `python3 quickstart.py` if needed.
The helper creates a private `.env`, a separate Compose project, local image and PostgreSQL volume.
It starts the API and worker, allows only the bundled internal API health target and waits for a real HTTP 200.
Open [your dashboard](http://127.0.0.1:8000/) and paste only the value of `PULSEWATCH_API_KEY` from
`.env` into the sign-in form. Look for **Local API** under **Up**. It runs every 30 seconds. This confirms local scheduling only. Test your real target and delivery channel separately.

**Trying PulseWatch for the first time?** [Share your setup experience](https://github.com/naninetha05/pulsewatch-monitoring/discussions).
Mention your OS, whether **Local API** reached **Up**, and the first step that was unclear.
Leave out keys, private URLs, logs and configuration files.

Keep `.env` private and back it up with your database. Stop with `docker compose stop` and resume with
`docker compose up -d`. The helper refuses existing configurations. If startup fails after creating
`.env`, check Docker and port 8000, then use `docker compose up --build -d --wait`. If **Local API**
is missing, add it using `http://api:8000/health` and a 30-second interval. For your own targets
copy the bundled policy to `policy.json`, set `PULSEWATCH_POLICY_FILE=./policy.json` in `.env`,
follow the [operations guide](OPERATIONS.md) and recreate the worker with `docker compose up -d --force-recreate worker`.

### Alternative without host Python

In a fresh checkout with Docker Desktop and port 8000 free, use a clean shell
without Compose, PulseWatch or Postgres overrides. On Linux add
`--user "$(id -u):$(id -g)"` after `--rm` for private file ownership.

```sh
docker compose -f bootstrap.yaml run --rm init
docker compose up --build -d --wait
```

Stop on errors. The initializer refuses an existing .env. Sign in at
http://127.0.0.1:8000 with PULSEWATCH_API_KEY from .env. Choose **Fill Docker
example**, then **Create**. Wait for Local API to show Up. Back up .env privately.

## Start locally

Use Python 3.12 or 3.13 in a virtual environment. From the repository root run
`python -m pip install -r requirements.txt`. Generate a private configuration
file once. The command refuses to overwrite an existing .env.

```sh
python -c "import secrets; from cryptography.fernet import Fernet; print('PULSEWATCH_API_KEY='+secrets.token_urlsafe(32),'PULSEWATCH_ENCRYPTION_KEY='+Fernet.generate_key().decode(),'POSTGRES_PASSWORD='+secrets.token_hex(24),sep=chr(10),file=open('.env','x'))"
python -m alembic upgrade head
python -m uvicorn app.main:app
```

Open the [dashboard](http://127.0.0.1:8000/) and enter the API key from your private
.env file. In a second terminal run `python demo.py` to populate synthetic
monitors in a disposable local instance. Use the same directory and environment.
The dashboard refreshes every 15 seconds during a signed-in session.

### Monitor the local API

In [interactive docs](http://127.0.0.1:8000/docs), use POST /api/v1/monitors
with the X-API-Key header and this JSON.

```json
{"name":"Local API","target_url":"http://127.0.0.1:8000/health","interval_seconds":30}
```

Start the worker from the same directory with
`python -m app.worker --allow http://127.0.0.1:8000/health`.
The first sample should arrive within a few seconds. Repeat --allow for other
approved endpoints. Use --once for one pass over due checks.

### Deployment choices

Use the private .env above. Copy `deploy/ci.json` to `policy.json` for a local health
check and add `PULSEWATCH_POLICY_FILE=./policy.json` to .env. The default policy
is empty. Run `docker compose up --build -d` and create a monitor for
`http://api:8000/health` in the dashboard at http://127.0.0.1:8000/.
Compose uses its own PostgreSQL volume. Preserve existing passwords on upgrade.

| Environment | Included | Operator supplies |
|---|---|---|
| Python | Separate API and worker commands | Migration, supervision, private policy and backups |
| **Docker Compose (recommended)** | PostgreSQL, migration, API and supervised worker | Secrets, approved targets and external alert receiver |
| Helm (advanced) | Migration Job, API and worker pods | PostgreSQL, image digest, credentials and optional policy Secret |
| Render Blueprint (advanced) | Paid web service, worker and shared PostgreSQL | Encryption key, policy JSON and a verified database migration plan |

PulseWatch includes a [Docker quickstart](#first-check-with-docker), dashboard search and health filters, and a [browser alert simulator](https://naninetha05.github.io/pulsewatch-monitoring/alerts.html).
The dashboard also includes a [recurring outage rule preview](OPERATIONS.md#community-alert-rules) and UTC timestamps in recurring alerts.
For example, three separate 503s in one hour can trigger an alert even if every retry succeeds. The notification lists when each outage began.
Use matching API and worker versions. Pin both services to the same release tag.
Read the [upgrade and deployment guide](OPERATIONS.md) before switching versions.

## Feature matrix

| Area | Available | Limits |
|---|---|---|
| Probes | HTTP GET/POST, headers, keyword, nested JSON assertions, WebSocket handshake, Docker inspect, HTTP/SOCKS5 proxies, host ICMP, TCP, DNS A/AAAA, TLS and domain expiry, heartbeat | Exact operator policy, ICMP requires a host ping utility, no regional quorum |
| Detection | Two consecutive unhealthy samples by default, optional failure ratio, configurable recovery | Staleness needs a running worker and external watchdog |
| Alerts | HTTPS webhooks, Slack, Discord, Telegram, SMTP, Teams, PagerDuty, Gotify, ntfy, quiet hours and reminders | Configure channels separately. Delivery can repeat after a transport failure |
| Access | Admin, editor, viewer, expiring keys and TOTP sessions | Per-process quotas, TLS and trusted proxy configuration are external |
| Reports | Hourly totals, recent chart, CSV and multiple public status pages with RSS and opt-in email | Sample-based uptime, new maintenance samples are excluded |

## What a result means

| Reading | Interpretation |
|---|---|
| HTTP 200–299 | Successful by default, subject to keyword and status policy |
| Other HTTP statuses | Fail unless explicitly accepted. GET redirects require exact per-hop approval |
| 0 | No usable HTTP status. Read the check kind, outcome and reason for non-HTTP probes |
| Over 1000 ms by default | Slow if otherwise reachable |
| Three intervals without samples | Stale even when the monitor has never reported |
| Maintenance | Scheduled suppression of checks and incident transitions |

Uptime is the fraction of reported samples that were reachable, not a
time-weighted availability guarantee. Missing periods add no samples. The
last 1, 7, 30 and 90 days are selectable. The chart displays up to 60 recent
samples. A spike is flagged above three times average latency and 100 ms
with at least five samples. RDAP only permits same-origin HTTPS redirects.

## Architecture

![Approved targets feed worker checks and external senders submit API samples. Storage feeds reporting and notification delivery.](docs/architecture.svg)

Read [Operations](OPERATIONS.md) for account roles, alert delivery, check policies,
migration, reporting and monitoring limits. See [Contributing](CONTRIBUTING.md)
and the [MIT license](LICENSE).

## Join the project

Pick a [beginner task](https://github.com/naninetha05/pulsewatch-monitoring/labels/good%20first%20issue)
or browse [help wanted](https://github.com/naninetha05/pulsewatch-monitoring/labels/help%20wanted).
Comment on an issue to coordinate, then follow the [contribution guide](CONTRIBUTING.md).
Questions belong in [Q&A](https://github.com/naninetha05/pulsewatch-monitoring/discussions/categories/q-a).
Share proposals in [Ideas](https://github.com/naninetha05/pulsewatch-monitoring/discussions/categories/ideas).

## Contributors

[![Contributors to PulseWatch](https://contrib.rocks/image?repo=naninetha05/pulsewatch-monitoring)](https://github.com/naninetha05/pulsewatch-monitoring/graphs/contributors)

Maintained by [@naninetha05](https://github.com/naninetha05).
[See everyone credited in the GitHub contributors graph](https://github.com/naninetha05/pulsewatch-monitoring/graphs/contributors).
Documentation, accessibility reviews, tests and reproducible bug reports are welcome.
