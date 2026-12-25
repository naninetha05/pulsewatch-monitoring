"""Remove one erroneous sample with an exclusive backup and an explicit confirmation."""

import argparse
from pathlib import Path

from sqlalchemy import select, update

from app.database import SessionLocal, require_schema
from app.models import Audit, Hourly, Metric, Monitor
from app.schemas import MetricOut, as_utc


def remove(mid: int, sample_id: int, backup: Path):
    with SessionLocal.begin() as db:
        db.execute(update(Monitor).where(Monitor.id == mid).values(enabled=Monitor.enabled))
        sample = db.scalar(select(Metric).filter_by(id=sample_id, monitor_id=mid))
        if sample is None:
            raise ValueError("Sample not found for this monitor")
        with backup.open("x", encoding="utf8") as out:
            out.write(MetricOut.model_validate(sample).model_dump_json())
        hour = as_utc(sample.recorded_at).replace(minute=0, second=0, microsecond=0)
        bucket = db.get(Hourly, (mid, hour))
        if bucket and not sample.maintenance:
            if bucket.samples == 1:
                db.delete(bucket)
            else:
                bucket.samples -= 1
                bucket.successful -= int(sample.up)
                bucket.latency_sum -= sample.latency_ms
        db.delete(sample)
        db.add(Audit(actor="local-admin", action=f"DELETE monitor={mid} sample={sample_id}"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--monitor", type=int, required=True)
    parser.add_argument("--sample", type=int, required=True)
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args()
    require_schema()
    remove(args.monitor, args.sample, args.backup)
