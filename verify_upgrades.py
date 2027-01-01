"""Run from the reviewed repository root with both historical tags available."""

import os
import subprocess
import sys
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text

for tag in ("v1.0.0", "v2.0.0", "v2.1.0", "v2.2.0", "v2.3.0", "v2.4.0", "v2.5.0"):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "source"
        archive = root / "fixture.zip"
        subprocess.run(
            ["git", "archive", "--format=zip", "-o", str(archive), tag, "app", "migrations", "alembic.ini"]
            if tag > "v2.0.0"
            else ["git", "archive", "--format=zip", "-o", str(archive), tag, "app"],
            check=True,
        )
        with zipfile.ZipFile(archive) as z:
            z.extractall(source)
        path = root / "legacy.db"
        url = "sqlite:///" + path.as_posix()
        if os.getenv("PW_TEST_PG") == "1" and os.getenv("GITHUB_ACTIONS") == "true":
            url = "postgresql+psycopg://postgres:ci@localhost:5432/legacy_" + tag[1] + tag[3]
        engine = create_engine(url)
        key = Fernet.generate_key()
        cipher = Fernet(key)
        payload = b'{"kind":"webhook","url":"https://example.org/"}'
        env = dict(os.environ, PULSEWATCH_DATABASE_URL=url, PULSEWATCH_ENCRYPTION_KEY=key.decode())
        if tag > "v2.0.0":
            subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=source, env=env, check=True)
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from app.models import Monitor,Metric,Alert;from app.database import SessionLocal;"
                    "db=SessionLocal();db.add(Monitor(id=1,name='existing',target_url='https://example.org/'));"
                    "db.flush();db.add(Metric(monitor_id=1,status_code=200,latency_ms=11.5,up=True));"
                    "db.add(Alert(id=1,monitor_id=1,message='original',severity='warning'));db.commit()",
                ],
                cwd=source,
                env=env,
                check=True,
            )
        else:
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from app import models; from app.database import engine; models.Base.metadata.create_all(engine)",
                ],
                cwd=source,
                env=env,
                check=True,
            )
            with engine.begin() as db:
                db.exec_driver_sql(
                    "INSERT INTO monitors VALUES (1,'existing','https://example.org/',60,true,CURRENT_TIMESTAMP)"
                )
                db.exec_driver_sql("INSERT INTO metrics VALUES (1,1,11.5,200,true,CURRENT_TIMESTAMP)")
                db.exec_driver_sql("INSERT INTO alerts VALUES (1,1,'warning','original',false,CURRENT_TIMESTAMP)")
                if tag == "v2.0.0":
                    db.exec_driver_sql("CREATE TABLE alembic_version(version_num VARCHAR(32) PRIMARY KEY)")
                    db.exec_driver_sql("INSERT INTO alembic_version VALUES ('v2')")
                    db.exec_driver_sql("INSERT INTO accounts VALUES (3,'old','editor','digest',NULL,0)")
                    db.execute(
                        text("INSERT INTO channels VALUES (1,:encrypted)"),
                        {"encrypted": cipher.encrypt(payload).decode()},
                    )
                    db.exec_driver_sql("INSERT INTO deliveries VALUES(1,1,1,'Opened [critical]',1,1)")
        for args in (["upgrade", "head"], ["check"]):
            subprocess.run([sys.executable, "-m", "alembic", *args], check=True, env=env)
        db = engine.connect()
        assert db.exec_driver_sql("SELECT id,name FROM monitors").fetchall() == [(1, "existing")]
        assert db.exec_driver_sql("SELECT id,message FROM alerts").fetchall() == [(1, "original")]
        assert db.exec_driver_sql("SELECT id,latency_ms FROM metrics").fetchall() == [(1, 11.5)]
        if tag == "v2.0.0":
            assert db.exec_driver_sql("SELECT digest FROM accounts").fetchall() == [("digest",)]
            assert cipher.decrypt(db.exec_driver_sql("SELECT encrypted FROM channels").scalar_one().encode()) == payload
            assert db.exec_driver_sql("SELECT attempts FROM deliveries").fetchall() == [(1,)]
        print(tag, "OK", db.exec_driver_sql("SELECT version_num FROM alembic_version").fetchone()[0], flush=True)
        db.close()
        engine.dispose()
