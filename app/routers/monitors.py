import time
from datetime import timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from app import incidents, models, schemas
from app.config import settings
from app.database import get_db
from app.security import require_api_key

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
    db.commit()
    db.refresh(monitor)
    return monitor


@router.get("/monitors", response_model=list[schemas.MonitorOut])
def list_monitors(db: Session = Depends(get_db)):
    return db.scalars(select(models.Monitor).order_by(models.Monitor.id)).all()


@router.get("/monitors/{monitor_id}", response_model=schemas.MonitorOut)
def get_monitor(monitor_id: int, db: Session = Depends(get_db)):
    return _get_monitor(db, monitor_id)


@router.patch("/monitors/{monitor_id}", response_model=schemas.MonitorOut)
def update_monitor(monitor_id: int, payload: schemas.MonitorUpdate, db: Session = Depends(get_db)):
    monitor = _get_monitor(db, monitor_id)
    for field, value in payload.model_dump(exclude_unset=True, exclude_none=True).items():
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
    up = 200 <= payload.status_code < 300 if payload.outcome == "unknown" else payload.outcome in {"up", "warning"}
    return incidents.record(db, monitor, models.Metric(monitor_id=monitor_id, up=up, **payload.model_dump()))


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
        select(models.Monitor, models.Metric, paused)
        .outerjoin(models.Metric, models.Metric.id == latest_id)
        .order_by(models.Monitor.name)
    )
    if ids is not None:
        stmt = stmt.where(models.Monitor.id.in_(ids))
    result = []
    for monitor, sample, maintenance in db.execute(stmt):
        state = "Waiting"
        if maintenance:
            state = "Maintenance"
        elif not monitor.enabled:
            state = "Disabled"
        elif (
            sample is None
            and now - monitor.created_at.replace(tzinfo=monitor.created_at.tzinfo or timezone.utc).timestamp()
            >= monitor.interval_seconds * 3
        ):
            state = "Stale"
        elif sample:
            state = "Up" if sample.up else "Down"
            if sample.up and sample.latency_ms > settings.alert_latency_ms:
                state = "Slow"
            if sample.outcome == "warning":
                state = "Warning"
            recorded = sample.recorded_at
            if recorded.tzinfo is None:
                recorded = recorded.replace(tzinfo=timezone.utc)
            if models.utcnow() - recorded > timedelta(seconds=3 * monitor.interval_seconds):
                state = "Stale"
        result.append(
            {
                "id": monitor.id,
                "name": monitor.name,
                "state": state,
                "latest": schemas.MetricOut.model_validate(sample) if sample else None,
            }
        )
    return result
