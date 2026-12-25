# PulseWatch roadmap

This is a proposed direction for the next releases. Scope depends on feedback and contributor availability.

## 2.1 · Reliability and safe upgrades (pending release)

- Verify channel isolation, failure scheduling and recovery for upgraded incidents.
- Validate database migrations, maintenance accounting and WAL-safe restore.
- Require passing tests before tag-based image publication.

## Contributor opportunities

- [Document a working heartbeat sender](https://github.com/naninetha05/pulsewatch-monitoring/issues/17) so operators can verify their first scheduled job.
- [Make live updates screen reader friendly](https://github.com/naninetha05/pulsewatch-monitoring/issues/18) while preserving announcements for failures and recovery.
- [Test notification quiet hours](https://github.com/naninetha05/pulsewatch-monitoring/issues/19) across midnight and at boundary hours.

## 2.2 · Safer operations

- [Preview retention cleanup](https://github.com/naninetha05/pulsewatch-monitoring/issues/20) before deleting old samples.
- Explore opt-in provider integration tests using disposable channels.
- Document measured worker throughput and resource use under load.

## Exploring

Multi-region checks and localized status pages need feedback from people operating PulseWatch. [Share your use case](https://github.com/naninetha05/pulsewatch-monitoring/discussions/categories/ideas) before starting a large change.

[Find a first issue](https://github.com/naninetha05/pulsewatch-monitoring/labels/good%20first%20issue) · [Contribution guide](CONTRIBUTING.md)

