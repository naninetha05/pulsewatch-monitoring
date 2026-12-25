import base64
import hashlib
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import models, notify, reports, security
from app.config import settings
from app.database import get_db, require_schema
from app.incidents import stale_ids
from app.routers import monitors


@asynccontextmanager
async def lifespan(_: FastAPI):
    require_schema()
    reports.invalidate()
    yield


app = FastAPI(title="PulseWatch", version="2.0.0+audit", lifespan=lifespan)
app.include_router(monitors.router)
app.include_router(reports.private)
app.include_router(reports.router)
app.include_router(security.router)
app.include_router(notify.router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError):
    # Non-finite input must never be echoed back through a JSON error response.
    return JSONResponse(
        status_code=422,
        content={"detail": [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]},
    )


page = Path(__file__).with_name("dashboard.html")
inline = re.findall(r"<script>(.*?)</script>", page.read_text(encoding="utf-8"), re.S)
hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in inline)


@app.middleware("http")
async def headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    csp = "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    if request.url.path in ("/", "/status"):
        csp += f"; default-src 'self'; script-src 'self' {hashes}; style-src 'self' 'unsafe-inline'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = csp
    return response


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def last_worker(db: Session) -> float:
    return db.scalar(select(func.max(models.WorkerState.last_seen))) or 0


@app.get("/ready")
def ready(db: Session = Depends(get_db)) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    if settings.require_worker and time.time() - last_worker(db) > settings.worker_timeout:
        raise HTTPException(503, "Worker heartbeat missing")
    return {"status": "ready"}


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus(db: Session = Depends(get_db)) -> str:
    delivery = models.Delivery
    values = {
        "monitors_total": db.scalar(select(func.count(models.Monitor.id))),
        "open_alerts": db.scalar(select(func.count(models.Alert.id)).filter_by(resolved=False)),
        "worker_last_seen_seconds": last_worker(db),
        "workers_live": db.scalar(
            select(func.count(models.WorkerState.id)).where(
                models.WorkerState.last_seen >= time.time() - settings.worker_timeout
            )
        ),
        "stale_monitors": len(stale_ids(db)),
        "deliveries_pending": db.scalar(select(func.count(delivery.id)).filter_by(finished=False, failed=False)),
        "delivery_failures_total": db.scalar(select(func.sum(models.WorkerState.delivery_failures))),
        "failed_auth_total": security.failed_auth_total(),
    }
    lines = []
    for name, val in values.items():
        kind = "counter" if name in ("delivery_failures_total", "failed_auth_total") else "gauge"
        lines.extend([f"# TYPE pulsewatch_{name} {kind}", f"pulsewatch_{name} {val or 0}"])
    for channel, reason, count in db.execute(
        select(delivery.channel, delivery.last_error, func.count())
        .where(delivery.last_error != "", delivery.failed | ~delivery.finished)
        .group_by(delivery.channel, delivery.last_error)
    ):
        label = re.sub(r"[^A-Za-z0-9_]", "_", reason)[:64]
        lines.append(f'pulsewatch_channel_failures{{channel_id="{channel}",reason="{label}"}} {count}')
    return "\n".join(lines) + "\n"


@app.get("/status", include_in_schema=False)
@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(page)
