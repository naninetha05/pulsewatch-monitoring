# PulseWatch roadmap

[Release history](CHANGELOG.md) · [Contributor guide](CONTRIBUTING.md)

## 2.5.0 under review

The candidate combines scheduler fairness, bounded probes, alert recovery, scoped heartbeats, operator diagnostics and accessible chart controls. Review the migration and delivery changes in [Operations](OPERATIONS.md) before testing. No stable tag has been assigned to this build.

## Help validate the changes

- Verify [live announcements](https://github.com/naninetha05/pulsewatch-monitoring/issues/18) using an actual screen reader. Check that unchanged refreshes stay silent.
- Extend [quiet-hour tests](https://github.com/naninetha05/pulsewatch-monitoring/issues/19) to DST transitions and repeated minutes.
- Verify the [retention preview](https://github.com/naninetha05/pulsewatch-monitoring/issues/20) cutoff against a disposable database. The command now prints the boundary.
- Try [chart navigation](https://github.com/naninetha05/pulsewatch-monitoring/issues/23) with a keyboard and touch device across all periods.
- Run a fresh installation with five volunteers. Record time to first check, first verified alert and whether each person can explain an incident. Do not collect keys or private URLs.

## Later decisions

Consider cross-region checks and a versioned preview API after measuring load and collecting operator feedback. Keep compatibility fixtures and a rollback rehearsal for any breaking change.
