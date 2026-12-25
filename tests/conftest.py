import os
import tempfile

_temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
# Never use a developer's configured connection for drop_all. PostgreSQL CI uses a dedicated isolated schema.
os.environ["PULSEWATCH_DATABASE_URL"] = f"sqlite:///{_temp.name}/test.db"
if os.environ.get("PW_TEST_PG") == "1" and os.environ.get("GITHUB_ACTIONS") == "true":
    os.environ["PULSEWATCH_DATABASE_URL"] = "postgresql+psycopg://postgres:ci@localhost:5432/pulsewatch_test"

os.environ["PULSEWATCH_API_KEY"] = "test-only"
os.environ["PULSEWATCH_ALERT_LATENCY_MS"] = "1000"

import pytest
from fastapi.testclient import TestClient

from app.database import Base, engine
from app.main import app


@pytest.fixture()
def client(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "api_key", "unit")
    Base.metadata.drop_all(bind=engine)
    monkeypatch.setattr(settings, "rate_limit", 10000)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS alembic_version(version_num VARCHAR(32) PRIMARY KEY)")
        conn.exec_driver_sql("DELETE FROM alembic_version")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('reliability_03')")
    with TestClient(app, headers={"X-API-Key": "unit"}) as c:
        yield c
    Base.metadata.drop_all(bind=engine)
