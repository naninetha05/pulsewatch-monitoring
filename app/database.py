from functools import lru_cache
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

connect_args = {"check_same_thread": False, "timeout": 15} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

if engine.dialect.name == "sqlite":

    @event.listens_for(engine, "connect")
    def sqlite_options(conn, record):
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA cache_size=-8192")


class Base(DeclarativeBase):
    pass


@lru_cache
def schema_head():
    return ScriptDirectory(str(Path(__file__).resolve().parent.parent / "migrations")).get_current_head()


def require_schema():
    with engine.connect() as db:
        schema = inspect(db)
        if not schema.has_table("worker_states") or (
            not schema.has_table("alembic_version")
            or db.scalar(text("SELECT version_num FROM alembic_version")) != schema_head()
        ):
            raise RuntimeError(
                "PulseWatch schema is missing or outdated. Run python -m alembic upgrade head before startup."
            )


def get_db():
    with SessionLocal() as db:
        yield db
