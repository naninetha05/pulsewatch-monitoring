"""Confirmed, page-scoped email notifications. Never send private event details."""

import logging
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import notify
from app.config import settings
from app.database import SessionLocal, get_db
from app.models import Channel, Event, Monitor, Subscriber
from app.security import _limit, cipher, digest, public_limit

router = APIRouter(dependencies=[Depends(public_limit)])


def ids(page: str):
    if page == "":
        return settings.public_ids
    status = settings.public_pages.get(page)
    return status.ids if status else []


def smtp(db: Session):
    if settings.subscription_channel:
        row = db.scalar(select(Channel).where(Channel.key == settings.subscription_channel))
        if row and (destination := notify.decode(row)).kind == "email":
            return destination
    raise HTTPException(503, "Email subscriptions disabled")


class Request(BaseModel):
    address: str = Field(max_length=254, pattern=r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}$")
    action: Literal["subscribe", "unsubscribe"]
    code: str = Field(default="", max_length=512)


@router.get("/subscriptions")
@router.get("/subscriptions/{page}")
def available(page: str = "", db: Session = Depends(get_db)) -> dict[str, bool]:
    try:
        smtp(db)
    except HTTPException:
        return {"enabled": False}
    return {"enabled": bool(ids(page))}


@router.post("/subscriptions")
@router.post("/subscriptions/{page}")
def manage(body: Request, page: str = "", db: Session = Depends(get_db)) -> dict[str, str]:
    if not ids(page):
        raise HTTPException(404, "Unknown status page")
    address = body.address.lower()
    key = digest(page + ":" + address)
    payload = (body.action + ":" + key).encode()
    box = cipher()
    if not body.code:
        _limit("subscription-mail", 10, db)
        _limit("subscription:" + digest(address), 1, db)
        dest = smtp(db)
        dest.recipient = address
        code = box.encrypt(payload).decode()
        db.rollback()
        try:
            notify.send(
                dest,
                f"To {body.action} on the {page or 'default'} status page, "
                f"paste this code there within 15 minutes. Ignore unexpected requests.\n\n{code}",
            )
        except Exception:
            raise HTTPException(503, "Email delivery unavailable") from None
        return {"message": "Check your inbox and paste the confirmation code here."}
    from cryptography.fernet import InvalidToken

    try:
        if not secrets.compare_digest(box.decrypt(body.code.encode(), ttl=900), payload):
            raise InvalidToken
    except InvalidToken:
        raise HTTPException(422, "Invalid or expired confirmation code") from None
    from app.worker import claim

    if not claim("confirm:" + digest(body.code), 900):
        raise HTTPException(422, "Confirmation code already used")
    row = db.get(Subscriber, key)
    if body.action == "unsubscribe":
        if row:
            db.delete(row)
    elif not row:
        smtp(db)
        db.add(
            Subscriber(
                key=key,
                page=page,
                encrypted=box.encrypt(address.encode()).decode(),
                cursor=db.scalar(select(func.max(Event.id))) or 0,
            )
        )
    db.commit()
    return {"message": "Subscription confirmed." if body.action == "subscribe" else "Unsubscribed."}


def deliver() -> None:
    from app.worker import claim

    with SessionLocal() as db:
        keys = list(db.scalars(select(Subscriber.key)))
    for key in keys:
        with SessionLocal() as db:
            sub = db.get(Subscriber, key)
            if not sub or not ids(sub.page):
                continue
            events = db.execute(
                select(Event.id, Event.kind, Monitor.name)
                .join(Monitor, Monitor.id == Event.monitor_id)
                .where(Event.monitor_id.in_(ids(sub.page)), Event.id > sub.cursor)
                .order_by(Event.id)
                .limit(20)
            ).all()
            if not events:
                continue
            page = sub.page
            dest = smtp(db)
            dest.recipient = cipher().decrypt(sub.encrypted.encode()).decode()
            db.rollback()
            if not claim("sub:" + key, 60):
                continue
            current = db.get(Subscriber, key)
            if not current or current.cursor >= events[0][0]:
                continue
            db.rollback()
            try:
                notify.send(
                    dest,
                    "\n".join(f"{name}: {kind}" for _, kind, name in events)
                    + f"\nManage or unsubscribe on /status{('/' + page) if page else ''}",
                )
            except Exception:
                logging.getLogger(__name__).warning("Public status email failed")
                continue
            current = db.get(Subscriber, key)
            if current:
                current.cursor = events[-1][0]
                db.commit()
