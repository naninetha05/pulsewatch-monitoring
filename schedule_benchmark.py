"""Measure the second cycle of 200 ten-second checks against local HTTP."""

import os
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Target(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 64


def main():
    with tempfile.TemporaryDirectory() as tmp, Server(("127.0.0.1", 0), Target) as server:
        os.environ["PULSEWATCH_DATABASE_URL"] = "sqlite:///" + (Path(tmp) / "load.db").as_posix()
        from sqlalchemy import select

        from app import models, worker
        from app.database import Base, SessionLocal, engine

        if engine.url.database != (Path(tmp) / "load.db").as_posix():
            raise RuntimeError("Expected a disposable SQLite database")
        Base.metadata.create_all(engine)
        urls = [f"http://127.0.0.1:{server.server_port}/{i}" for i in range(200)]
        with SessionLocal.begin() as db:
            db.add_all(models.Monitor(name=str(i), target_url=url, interval_seconds=10) for i, url in enumerate(urls))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stop = threading.Event()
        job = threading.Thread(target=worker.serve, args=({}, set(urls), False, stop))
        start = time.monotonic()
        job.start()
        try:
            while time.monotonic() - start < 90:
                with SessionLocal() as db:
                    samples = {}
                    for mid, t, up in db.execute(
                        select(models.Metric.monitor_id, models.Metric.recorded_at, models.Metric.up).order_by(
                            models.Metric.id
                        )
                    ):
                        assert up
                        samples.setdefault(mid, []).append(t)
                if len(samples) == 200 and min(map(len, samples.values())) >= 2:
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("Timed out waiting for 400 successful checks")
        finally:
            stop.set()
            job.join(10)
            server.shutdown()
            engine.dispose()
        lag = sorted((times[1] - times[0]).total_seconds() - 10 for times in samples.values())
        print(f"200 monitors, interval 10s, p95 completion lag {lag[189]:.3f}s, max {max(lag):.3f}s")
        assert not job.is_alive()
        assert lag[189] < 2


if __name__ == "__main__":
    main()
