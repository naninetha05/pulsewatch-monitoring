"""Validate and provision a trusted local installation manifest."""

import argparse
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["validate", "apply"])
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    os.environ["PULSEWATCH_CONFIG"] = str(args.file)
    try:
        import yaml  # type: ignore[import-untyped]

        from app.database import SessionLocal, require_schema
        from app.models import Monitor
        from app.notify import Destination
        from app.schemas import MonitorCreate
        from app.security import cipher
        from app.worker import Policy, approved_url

        data = yaml.safe_load(args.file.read_text(encoding="utf8"))
        policy = {approved_url(k): Policy.model_validate(v) for k, v in data.get("policy", {}).items()}
        channels = [Destination.model_validate(x) for x in data.get("channels", [])]
        for channel in channels:
            channel.validate_route()
        monitors = [MonitorCreate.model_validate(x) for x in data.get("monitors", [])]
        if len({m.name for m in monitors}) != len(monitors) or len({d.identity() for d in channels}) != len(channels):
            raise ValueError()
        for m in monitors:
            target = policy[str(m.target_url)]
            if m.probe_kind and m.probe_kind != target.kind and m.probe_kind not in target.alternates:
                raise ValueError()
        if args.action == "apply":
            require_schema()
            with SessionLocal() as db:
                if db.query(Monitor).first():
                    raise ValueError("Use only for an empty installation")
                from app.models import Channel

                if db.query(Channel).first():
                    raise ValueError()
                for m in monitors:
                    db.add(Monitor(**m.model_dump(mode="json")))
                for dest in channels:
                    encrypted = cipher().encrypt(dest.model_dump_json().encode()).decode()
                    db.add(Channel(key=dest.name or None, encrypted=encrypted))
                db.commit()
        print(f"{args.action} OK · {len(monitors)} monitors · {len(channels)} channels")
    except Exception:
        raise SystemExit("Check manifest, migration, encryption key and empty installation before applying") from None


if __name__ == "__main__":
    main()
