"""Opt-in SQLite snapshots in a private operator-owned directory."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.database import engine, get_db
from app.security import _limit, require_admin

router = APIRouter(prefix="/api/v1/admin/backups", dependencies=[Depends(require_admin)])


def directory() -> Path:
    root = Path(settings.backup_dir)
    if engine.dialect.name != "sqlite" or not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise HTTPException(409, "Configure a private SQLite backup directory on the server")
    return root


@router.get("")
def snapshots() -> list[str]:
    return sorted(
        (p.stem for p in directory().glob("backup-*.db") if p.is_file() and not p.is_symlink()),
        key=lambda name: (directory() / (name + ".db")).stat().st_mtime,
        reverse=True,
    )


def copy_database(source: Path, prefix: str) -> dict[str, str]:
    target = directory() / f"{prefix}-{uuid4().hex}.db"
    if source.is_symlink() or not source.is_file():
        raise HTTPException(404, "Database not found")
    try:
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except OSError:
        raise HTTPException(503, "Cannot create snapshot") from None
    try:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(target)) as out:
                src.backup(out, pages=256)
                if out.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError()
                out.execute("SELECT version_num FROM alembic_version").fetchone()
                out.execute("SELECT id FROM monitors LIMIT 1").fetchone()
    except sqlite3.Error:
        target.unlink(missing_ok=True)
        raise HTTPException(409, "Snapshot verification failed") from None
    return {"file": target.name}


@router.post("/{name}/rehearse")
def rehearse(name: str, db: Session = Depends(get_db)) -> dict[str, int | str]:
    """Restore to a temporary database and verify the schema and relationships."""
    import re

    from app.database import schema_head

    if not re.fullmatch("backup-[0-9a-f]{32}", name):
        raise HTTPException(404, "Unknown backup")
    root = directory()
    _limit("backup", 3, db)
    path = root / copy_database(root / (name + ".db"), "drill")["file"]
    try:
        with closing(sqlite3.connect(path)) as test:
            if (
                test.execute("SELECT version_num FROM alembic_version").fetchone() != (schema_head(),)
                or test.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise HTTPException(409, "Migration or foreign key check failed")
            return {
                "schema": schema_head(),
                "monitors": test.execute("SELECT count(*) FROM monitors").fetchone()[0],
                "samples": test.execute("SELECT count(*) FROM metrics").fetchone()[0],
            }
    except sqlite3.Error:
        raise HTTPException(409, "Rehearsal failed") from None
    finally:
        path.unlink(missing_ok=True)


@router.post("")
def create(db: Session = Depends(get_db)) -> dict[str, str]:
    directory()
    _limit("backup", 3, db)
    return copy_database(Path(engine.url.database or ""), "backup")


@router.post("/{name}/restore")
def restore(name: str, db: Session = Depends(get_db)) -> dict[str, str]:
    import re

    if not re.fullmatch("backup-[0-9a-f]{32}", name):
        raise HTTPException(404, "Unknown backup")
    _limit("backup", 3, db)
    return copy_database(directory() / (name + ".db"), "restored")
