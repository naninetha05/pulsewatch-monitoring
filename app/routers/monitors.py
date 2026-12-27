import secrets
import time
from datetime import timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy import delete, exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import incidents, models, schemas
from app.config import settings
from app.database import get_db
from app.security import digest, public_limit, require_admin, require_api_key

pings = APIRouter(prefix="/api/v1", dependencies=[Depends(public_limit)])

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])


def _get_monitor(db: Session, monitor_id: int) -> models.Monitor:
    monitor = db.get(models.Monitor, monitor_id)
    if monitor is None:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return monitor


@router.post("/monitors", response_model=schemas.MonitorOut, status_code=201)
def create_monitor(payload: schemas.MonitorCreate, db: Session = Depends(get_db)):
    if db.scalar(select(models.Monitor).where(models.Monitor.name == payload.name)):
        raise HTTPException(status_code=409, detail="Monitor name already exists")
    data = payload.model_dump()
    data["target_url"] = str(payload.target_url)
    monitor = models.Monitor(**data)
    db.add(monitor)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(models.Monitor.id).filter_by(name=payload.name)):
            raise HTTPException(409, "Monitor name already exists") from None
        raise
    db.refresh(monitor)
    return monitor


@router.post("/monitors/{monitor_id}/heartbeat-token", dependencies=[Depends(require_admin)])
def rotate_ping(monitor_id: int, db: Session = Depends(get_db)) -> dict[str, str]:
    monitor = _get_monitor(db, monitor_id)
    if monitor.probe_kind != "heartbeat":
        raise HTTPException(409, "Select heartbeat first")
    token = secrets.token_urlsafe(32)
    monitor.heartbeat_digest = digest(token)
    db.commit()
    return {"token": token}


@pings.post("/monitors/{monitor_id}/ping", status_code=204)
def ping(monitor_id: int, x_heartbeat_token: str = Header(), db: Session = Depends(get_db)):
    monitor = db.get(models.Monitor, monitor_id, with_for_update=True)
    if not (
        monitor
        and monitor.enabled
        and monitor.probe_kind == "heartbeat"
        and monitor.heartbeat_digest
        and secrets.compare_digest(monitor.heartbeat_digest, digest(x_heartbeat_token))
    ):
        raise HTTPException(403, "Invalid heartbeat")
    incidents.ingest(db, monitor, schemas.MetricIn(status_code=200, latency_ms=0, check_kind="heartbeat"))
    return Response(status_code=204)


@router.get("/monitors", response_model=list[schemas.MonitorOut])
def list_monitors(db: Session = Depends(get_db)):
    return db.scalars(select(models.Monitor).order_by(models.Monitor.id)).all()


@router.get("/monitors/{monitor_id}", response_model=schemas.MonitorOut)
def get_monitor(monitor_id: int, db: Session = Depends(get_db)):
    return _get_monitor(db, monitor_id)


@router.patch("/monitors/{monitor_id}", response_model=schemas.MonitorOut)
def update_monitor(monitor_id: int, payload: schemas.MonitorUpdate, db: Session = Depends(get_db)):
    monitor = _get_monitor(db, monitor_id)
    db.execute(delete(models.Lease).where(models.Lease.key == f"monitor:{monitor_id}"))
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is None and field not in schemas.MonitorOptions.model_fields:
            continue
        if field in {"target_url", "probe_kind"} and str(value) != getattr(monitor, field):
            monitor.approval = None
            monitor.heartbeat_digest = None
        setattr(monitor, field, str(value) if field == "target_url" else value)
    if not monitor.enabled:
        incidents.change(db, monitor, None, "monitor disabled")
    db.commit()
    db.refresh(monitor)
    return monitor


@router.delete("/monitors/{monitor_id}", status_code=204)
def delete_monitor(monitor_id: int, db: Session = Depends(get_db)):

    _get_monitor(db, monitor_id)
    if monitor_id in settings.public_ids:
        raise HTTPException(409, "Remove the public status ID before deleting this monitor")
    for model in (models.Event, models.Maintenance, models.Delivery, models.Hourly, models.Alert, models.Metric):
        db.execute(delete(model).where(model.monitor_id == monitor_id))
    db.execute(delete(models.Lease).where(models.Lease.key == f"monitor:{monitor_id}"))
    db.execute(delete(models.RequestCounter).where(models.RequestCounter.bucket == f"status:{monitor_id}"))
    models.bump_status(db)
    db.execute(delete(models.Monitor).where(models.Monitor.id == monitor_id))
    db.commit()
    return Response(status_code=204)


@router.post("/monitors/{monitor_id}/metrics", response_model=schemas.MetricOut, status_code=201)
def ingest_metric(monitor_id: int, payload: schemas.MetricIn, db: Session = Depends(get_db)):
    monitor = _get_monitor(db, monitor_id)
    return incidents.ingest(db, monitor, payload)


ingest_metric.records_sample = True  # type: ignore[attr-defined]


@router.get("/monitors/{monitor_id}/metrics", response_model=list[schemas.MetricOut])
def list_metrics(monitor_id: int, limit: int = 100, db: Session = Depends(get_db)):
    _get_monitor(db, monitor_id)
    limit = max(1, min(limit, 1000))
    stmt = (
        select(models.Metric)
        .where(models.Metric.monitor_id == monitor_id)
        .order_by(models.Metric.recorded_at.desc(), models.Metric.id.desc())
        .limit(limit)
    )
    return db.scalars(stmt).all()


@router.get("/alerts", response_model=list[schemas.AlertOut])
def list_alerts(
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    resolved: bool | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(models.Alert).order_by(models.Alert.id.desc())
    if resolved is not None:
        stmt = stmt.where(models.Alert.resolved == resolved)
    return db.scalars(stmt.limit(limit).offset(offset)).all()


@router.get("/overview", response_model=list[schemas.Service])
def overview(db: Session = Depends(get_db)):
    return service_rows(db)


def service_rows(db: Session, ids: list[int] | None = None):
    latest_id = (
        select(models.Metric.id)
        .where(models.Metric.monitor_id == models.Monitor.id)
        .order_by(models.Metric.id.desc())
        .limit(1)
        .correlate(models.Monitor)
        .scalar_subquery()
    )
    now = time.time()
    paused = exists(
        select(models.Maintenance.id).where(
            models.Maintenance.monitor_id == models.Monitor.id,
            models.Maintenance.start <= now,
            models.Maintenance.end > now,
        )
    )
    stmt = (
        select(
            models.Monitor,
            models.Metric,
            paused,
            select(models.Alert.id)
            .where(models.Alert.monitor_id == models.Monitor.id, models.Alert.resolved.is_(False))
            .limit(1)
            .scalar_subquery(),
        )
        .outerjoin(models.Metric, models.Metric.id == latest_id)
        .order_by(models.Monitor.name)
    )
    if ids is not None:
        stmt = stmt.where(models.Monitor.id.in_(ids))
    result = []
    for monitor, sample, maintenance, incident in db.execute(stmt):
        state = "Waiting"
        stale_after = 3 * monitor.interval_seconds
        if monitor.probe_kind == "heartbeat":
            stale_after = max(stale_after, monitor.interval_seconds + (monitor.grace_seconds or 0))
        if maintenance:
            state = "Maintenance"
        elif not monitor.enabled:
            state = "Disabled"
        elif (
            sample is None
            and now - monitor.created_at.replace(tzinfo=monitor.created_at.tzinfo or timezone.utc).timestamp()
            >= stale_after
        ):
            state = "Stale"
        elif sample:
            state = "Up" if sample.up else "Down"
            if sample.up and sample.latency_ms > (monitor.slow_ms or settings.alert_latency_ms):
                state = "Slow"
            if sample.outcome == "warning":
                state = "Warning"
            recorded = sample.recorded_at
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=timezone.utc)
            if models.utcnow() - recorded > timedelta(seconds=stale_after):
                state = "Stale"
        result.append(
            {
                "id": monitor.id,
                "name": monitor.name,
                "state": state,
                "monitor": monitor,
                "incident": incident,
                "latest": schemas.MetricOut.model_validate(sample) if sample else None,
            }
        )
    return result
