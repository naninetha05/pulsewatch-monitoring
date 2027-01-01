# PulseWatch roadmap

[Release history](CHANGELOG.md) · [Contributor guide](CONTRIBUTING.md)

## 3.0.0 development plan

Work in progress. Keep 2.5.0 as the stable install until the release checks pass.

Available for local testing on the development branch are historical rule replay,
incident explanations, delivery attempt history, worker policy previews and
SQLite restore rehearsals. Validate these with real operator feedback before release.

- Preview — simulated quiet-hours walkthrough, service sorting and
  ntfy/Gotify delivery adapters. Verify delivery against real servers.
- Installation — Docker-only bootstrap, secure credentials, guided setup,
  backups, restore drills and rollback tests with existing SQLite and PostgreSQL data.
- Operator experience — mobile dashboard, groups and tags, history bars,
  live charts, setup errors, visual notification configuration and test sends.
- Monitoring — extend existing DNS, TLS, heartbeat and HTTP checks. Evaluate
  database connectivity, Docker health without raw socket access, content
  changes, recurring maintenance and regional checks.
- Alerts — Teams and PagerDuty, plus retry, deduplication and recovery tests.
- Public status — independent pages, domains, branding, subscriptions,
  incident updates, maintenance announcements and historical availability.
- Demo — isolate each session, restrict targets to fixtures, disable external
  delivery and verify automatic cleanup before opening a free hosted trial.
- Release checks — migrations, CI, security, multi-architecture containers,
  load and soak tests, accessibility and independent review.

## 2.5.0

Version 2.5.0 combines scheduler fairness, bounded probes, alert recovery, scoped heartbeats, operator diagnostics and accessible chart controls. Review the migration and delivery changes in [Operations](OPERATIONS.md) before testing.

## Help validate the changes

- Verify [live announcements](https://github.com/naninetha05/pulsewatch-monitoring/issues/18) using an actual screen reader. Check that unchanged refreshes stay silent.
- Extend [quiet-hour tests](https://github.com/naninetha05/pulsewatch-monitoring/issues/19) to DST transitions and repeated minutes.
- Verify the [retention preview](https://github.com/naninetha05/pulsewatch-monitoring/issues/20) cutoff against a disposable database. The command now prints the boundary.
- Try [chart navigation](https://github.com/naninetha05/pulsewatch-monitoring/issues/23) with a keyboard and touch device across all periods.
- Run a fresh installation with five volunteers. Record time to first check, first verified alert and whether each person can explain an incident. Do not collect keys or private URLs.

## Later decisions

Consider cross-region checks and a versioned preview API after measuring load and collecting operator feedback. Keep compatibility fixtures and a rollback rehearsal for any breaking change.
