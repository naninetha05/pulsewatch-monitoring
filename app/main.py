import asyncio
import base64
import hashlib
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import backups, models, notify, replay, reports, security, subscriptions
from app.config import settings
from app.database import SessionLocal, get_db, require_schema
from app.incidents import stale_ids
from app.routers import monitors


@asynccontextmanager
async def lifespan(_: FastAPI):
    require_schema()
    if settings.require_https and (
        not settings.encryption_key or (settings.api_key and len(settings.api_key.strip()) < 24)
    ):
        raise RuntimeError("HTTPS deployment needs encryption and a strong bootstrap key or an admin account")
    if (settings.min_key_length or settings.require_https) and not settings.api_key:
        with SessionLocal() as db:
            if not db.scalar(
                select(models.Account.id)
                .where(
                    models.Account.role == "admin",
                    models.Account.expires_at.is_(None) | (models.Account.expires_at > time.time()),
                )
                .limit(1)
            ):
                raise RuntimeError("Provide a bootstrap key until an administrator exists")
    with SessionLocal() as db:
        if settings.subscription_channel or db.scalar(select(models.Channel.id).limit(1)):
            try:
                for channel in db.scalars(select(models.Channel)):
                    notify.decode(channel).validate_route()
                if settings.subscription_channel:
                    subscriptions.smtp(db)
            except notify.ChannelError as exc:
                # A blocked destination must not prevent the API from starting.
                # The channel remains visible for an operator to correct.
                import logging

                logging.getLogger(__name__).warning("Notification channel rejected at startup: %s", exc)
            except Exception:
                raise RuntimeError("Check notification configuration and the original encryption key") from None
    reports.invalidate()
    if not settings.worker_alert_url:
        yield
        return
    stop = asyncio.Event()
    task = asyncio.create_task(monitor_workers(stop, settings.worker_alert_url))
    try:
        yield
    finally:
        stop.set()
        await task


async def monitor_workers(stop: asyncio.Event, url: str):
    import logging

    delay = settings.worker_timeout
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except TimeoutError:
            try:
                await asyncio.to_thread(check_workers, url)
            except Exception:
                logging.getLogger(__name__).warning("Worker alert check unavailable")
            delay = min(30, settings.worker_timeout)


def check_workers(url: str):
    from app.database import SessionLocal
    from app.worker import claim

    with SessionLocal() as db:
        if time.time() - last_worker(db) <= settings.worker_timeout:
            return
    if claim("worker-offline-alert", 300):
        notify.send(notify.Destination(kind="webhook", url=url), "PulseWatch critical · No recent worker heartbeat")


app = FastAPI(title="PulseWatch", version="3.0.0", lifespan=lifespan)
app.mount("/ui-assets", StaticFiles(directory=Path(__file__).with_name("ui-assets")), name="ui-assets")
app.include_router(monitors.router)
app.include_router(monitors.pings)
app.include_router(reports.private)
app.include_router(reports.router)
app.include_router(security.router)
app.include_router(notify.router)
app.include_router(backups.router)
app.include_router(replay.router)
app.include_router(subscriptions.router)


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
    if settings.require_https and request.url.scheme != "https" and request.url.path not in ("/health", "/ready"):
        return JSONResponse({"detail": "HTTPS required"}, status_code=403, headers={"Cache-Control": "no-store"})
    host = request.url.hostname
    slug = next((key for key, value in settings.public_pages.items() if value.domain and value.domain == host), None)
    if slug:
        from fastapi.responses import RedirectResponse

        if request.url.path == "/":
            return RedirectResponse("/status/" + slug, headers={"Cache-Control": "no-store"})
        if request.url.path not in {
            "/status/" + slug,
            "/public/status/" + slug,
            "/feeds/" + slug,
            "/subscriptions/" + slug,
            "/favicon.svg",
        }:
            return JSONResponse({"detail": "Unknown status path"}, status_code=404)
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    csp = "frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    if request.url.path in ("/", "/status") or request.url.path.startswith("/status/"):
        csp += f"; default-src 'self'; script-src 'self' {hashes}; style-src 'self' 'unsafe-inline'"
    if request.url.path.startswith("/api/") or request.url.path == "/metrics":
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
    try:
        db.execute(text("SELECT 1"))
        stale = settings.require_worker and time.time() - last_worker(db) > settings.worker_timeout
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None
    if stale:
        raise HTTPException(503, "Worker heartbeat missing")
    return {"status": "ready"}


@app.get("/api/v1/admin/diagnostics", dependencies=[Depends(security.require_admin)])
def diagnostics(db: Session = Depends(get_db)) -> dict[str, str | int | float | None]:
    now = time.time()
    last = last_worker(db)
    lease, monitor, window = models.Lease, models.Monitor, models.Maintenance
    active = select(window.id).where(window.monitor_id == monitor.id, window.start <= now, window.end > now).exists()
    leases = (
        select(func.count())
        .select_from(monitor)
        .join(lease, lease.key == "monitor:" + monitor.id.cast(lease.key.type))
        .where(monitor.enabled.is_(True), monitor.approval.is_(True), ~active)
    )
    delivery = models.Delivery
    return {
        "metrics_auth": "dedicated token"
        if settings.metrics_token
        else "admin key"
        if settings.api_key
        else "disabled",
        "assistant": "External HTTPS endpoint enabled. Review what monitoring data leaves your server."
        if settings.ai_url
        else "off",
        "database": "Connected",
        "heartbeat_age": max(0, int(now - last)) if last else None,
        "active_leases": db.scalar(leases.where(lease.until > now)),
        "overdue_leases": db.scalar(leases.where(lease.until < now - settings.worker_timeout)),
        "queued": db.scalar(
            select(func.count(delivery.id)).where(delivery.finished.is_(False), delivery.failed.is_(False))
        ),
        "failed": db.scalar(select(func.count(delivery.id)).where(delivery.failed.is_(True))),
        "worker": "No recent heartbeat" if now - last > settings.worker_timeout else "Online",
        "lag": db.scalar(
            select(func.max(models.WorkerState.lag_seconds)).where(
                models.WorkerState.last_seen >= time.time() - settings.worker_timeout
            )
        ),
        "channels": db.scalar(select(func.count(models.Channel.id))),
        "retention_days": settings.retention_days,
        "threshold": settings.alert_latency_ms,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus(request: Request, db: Session = Depends(get_db)) -> str:
    import secrets

    if settings.metrics_token:
        valid = secrets.compare_digest(
            request.headers.get("Authorization", "").encode(), ("Bearer " + settings.metrics_token).encode()
        )
    else:
        valid = security._bootstrap(request.headers.get("X-API-Key", ""))
    if not valid:
        raise HTTPException(401, "Metrics credential required")
    delivery = models.Delivery
    values = {
        "oldest_overdue_seconds": db.scalar(
            select(func.max(models.WorkerState.lag_seconds)).where(
                models.WorkerState.last_seen >= time.time() - settings.worker_timeout
            )
        ),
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
        "failed_auth_total": security.failed_auth_total(db),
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


@app.get("/favicon.svg", include_in_schema=False)
def icon():
    return FileResponse(page.with_name("logo.svg"), media_type="image/svg+xml")


@app.get("/status/{slug}", include_in_schema=False)
def named_status(slug: str):
    if slug not in settings.public_pages:
        from fastapi import HTTPException

        raise HTTPException(404, "Unknown status page")
    return FileResponse(page)


@app.get("/status", include_in_schema=False)
@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(page)
