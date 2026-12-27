"""Authentication, authorization and account administration.

Bootstrap access uses the operator's environment key. Issued accounts may
exchange a key and TOTP for a short-lived, revocable bearer session.
"""

import logging
import secrets
import time
from collections import Counter
from datetime import datetime
from hashlib import sha256
from threading import Lock
from typing import Annotated, Literal, Never, cast

import pyotp
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, get_db
from app.models import Account, Audit, LoginSession, RequestCounter

logger = logging.getLogger(__name__)


def cipher() -> Fernet:
    if not settings.encryption_key:
        raise HTTPException(503, "Set PULSEWATCH_ENCRYPTION_KEY first")
    return Fernet(settings.encryption_key.encode())


def digest(key: str) -> str:
    return sha256(key.encode()).hexdigest()


# Per-process fixed windows. Authenticate first so clients sharing a proxy
# cannot spend another account's quota with bad credentials.
lock = Lock()
requests: Counter[str] = Counter()
window = 0
_failed_auth = 0


def failed_auth_total(db: Session | None = None) -> int:
    if settings.shared_limits:
        if db is None:
            with SessionLocal() as session:
                return failed_auth_total(session)
        return int(db.scalar(select(RequestCounter.hits).filter_by(bucket="failed", minute=-1)) or 0)
    with lock:
        return _failed_auth


def _increment(db: Session, bucket: str, minute: int) -> int:
    result = db.scalar(
        text("""
        INSERT INTO request_counters(bucket,minute,hits) VALUES (:bucket,:minute,1)
        ON CONFLICT(bucket,minute) DO UPDATE SET hits=request_counters.hits+1 RETURNING hits
    """),
        {"bucket": bucket, "minute": minute},
    )
    return int(result)


def _limit(bucket: str, maximum: int, db: Session) -> None:
    global window
    now = int(time.time())
    minute = now // 60
    if settings.shared_limits:
        if bucket.startswith("failed:"):
            _increment(db, "failed", -1)
        hits = _increment(db, digest(bucket), minute)
        db.commit()
        if hits > maximum:
            raise HTTPException(429, "Try again next minute", headers={"Retry-After": str(60 - now % 60)})
        return
    with lock:
        if window != minute:
            requests.clear()
            window = minute
        requests[bucket] += 1
        if requests[bucket] > maximum:
            raise HTTPException(429, "Try again next minute", headers={"Retry-After": str(60 - now % 60)})


def _ip(request: Request) -> str:
    # Only uvicorn interprets trusted proxy headers.
    return request.client.host if request.client else "unknown"


def public_limit(request: Request, db: Session = Depends(get_db)) -> None:
    _limit(f"public:{_ip(request)}", settings.public_rate_limit, db)


def _deny(request: Request, db: Session, message: str = "Invalid or expired credential") -> Never:
    global _failed_auth
    if settings.shared_limits:
        db.rollback()
    with lock:
        _failed_auth += 1
    ip = _ip(request)
    _limit(f"failed:{ip}", min(settings.failed_auth_limit, settings.rate_limit), db)
    logger.warning("Authentication failed for client %s", ip)
    raise HTTPException(401, message)


def _account_key(request: Request, db: Session, key: str, otp: str | None) -> Account:
    now = time.time()
    account = db.scalar(select(Account).where(Account.digest == digest(key)))
    if not account or (account.expires_at is not None and account.expires_at <= now):
        _deny(request, db)
    if account.factor:
        slot = int(now // 30)
        verifier = pyotp.TOTP(cipher().decrypt(account.factor.encode()).decode())
        if not otp or not verifier.verify(otp, for_time=int(now)):
            _deny(request, db, "Current OTP required")
        claimed = db.execute(
            update(Account)
            .where(Account.id == account.id, Account.digest == account.digest, Account.last_slot < slot)
            .values(last_slot=slot)
        )
        if not cast(CursorResult, claimed).rowcount:
            _deny(request, db, "OTP already used")
    return account


def _bearer(request: Request, authorization: str, db: Session) -> tuple[Account, LoginSession]:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        _deny(request, db)
    now = time.time()
    session = db.get(LoginSession, digest(token))
    if not session or session.expires_at <= now:
        _deny(request, db)
    account = db.get(Account, session.account_id)
    if not account or (account.expires_at is not None and account.expires_at <= now):
        _deny(request, db)
    return account, session


def _bootstrap(key: str) -> bool:
    return bool(settings.api_key and secrets.compare_digest(key.encode(), settings.api_key.encode()))


def browser_token(request: Request) -> str:
    # Never authenticate a simple cross-origin form or a navigation by cookie.
    if (
        request.url.scheme == "https"
        and request.headers.get("X-PulseWatch") == "dashboard"
        and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
        and request.headers.get("origin", str(request.base_url).rstrip("/")) == str(request.base_url).rstrip("/")
    ):
        return request.cookies.get("__Host-pulsewatch", "")
    return ""


def require_api_key(
    request: Request,
    x_api_key: str | None = Header(None),
    x_otp: str | None = Header(None),
    authorization: str | None = Header(None),
    db: Session = Depends(get_db),
) -> str:
    key = x_api_key or ""
    if not key and not authorization and (cookie := browser_token(request)):
        authorization = "Bearer " + cookie
    claimed_otp = False
    if authorization is not None:
        account, _ = _bearer(request, authorization, db)
        name, role, bucket = account.name, account.role, account.digest
    elif key and _bootstrap(key):
        name, role, bucket = "bootstrap", "admin", digest(key)
    elif key:
        account = _account_key(request, db, key, x_otp)
        name, role, bucket = account.name, account.role, account.digest
        claimed_otp = bool(account.factor)
    else:
        _deny(request, db, "API key or session required")

    _limit("key:" + bucket, settings.rate_limit, db)
    write = request.method not in {"GET", "HEAD"}
    endpoint = request.scope["endpoint"]
    if write and role == "viewer":
        raise HTTPException(403, "Insufficient role")
    # Metric rows already record check activity. Avoid a second table write
    # and commit for each externally submitted sample.
    if write and not getattr(endpoint, "records_sample", False):
        db.add(Audit(actor=name, action=request.method + " " + request.url.path[:240]))
    # Mutations persist their audit row and OTP claim in the same transaction.
    # Reads and the optional assistant have no database commit of their own.
    if (claimed_otp and not write) or (getattr(endpoint, "read_only_post", False) and role == "admin"):
        db.commit()
    return role


def require_admin(role: str = Depends(require_api_key)) -> None:
    if role != "admin":
        raise HTTPException(403, "Insufficient role")


Role = Literal["admin", "editor", "viewer"]
Expiry = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.-]+$")
    role: Role
    totp: bool = False
    expires_at: Expiry | None = None


class ChangeUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role | None = None
    expires_at: Expiry | None = None


class AccountSummary(NewUser):
    id: int


class IssuedKey(BaseModel):
    id: int
    api_key: str
    totp_seed: str | None = None


class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor: str
    action: str
    created_at: datetime


class Revoked(BaseModel):
    revoked: int


class SessionToken(BaseModel):
    access_token: str | None
    expires_at: float | None
    role: Role


router = APIRouter(prefix="/api/v1")
admin_router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


@router.post("/session")
def login(
    request: Request,
    response: Response,
    x_api_key: str | None = Header(None),
    x_otp: str | None = Header(None),
    db: Session = Depends(get_db),
) -> SessionToken:
    """Exchange an issued key and optional OTP. Bootstrap uses its existing key."""
    response.headers["Cache-Control"] = "no-store"
    if not x_api_key:
        _deny(request, db)
    if _bootstrap(x_api_key):
        _limit("key:" + digest(x_api_key), settings.rate_limit, db)
        return SessionToken(access_token=None, expires_at=None, role="admin")
    account = _account_key(request, db, x_api_key, x_otp)
    _limit("key:" + account.digest, settings.rate_limit, db)
    # Ensure rotation or revocation cannot interleave with issuing a
    # session from a stale key. Acquire the account lock before deletion
    # of expired sessions and retain it until the new session commits.
    claimed = db.execute(
        update(Account)
        .where(Account.id == account.id, Account.digest == digest(x_api_key))
        .values(last_slot=Account.last_slot)
    )
    if not cast(CursorResult, claimed).rowcount:
        _deny(request, db)
    db.refresh(account)
    now = time.time()
    expires = now + settings.session_minutes * 60
    if account.expires_at is not None:
        if account.expires_at <= now:
            _deny(request, db)
        expires = min(expires, account.expires_at)
    token = secrets.token_urlsafe(32)
    db.execute(delete(LoginSession).where(LoginSession.account_id == account.id, LoginSession.expires_at <= now))
    db.add(LoginSession(id=digest(token), account_id=account.id, expires_at=expires))
    db.add(Audit(actor=account.name, action="POST /api/v1/session"))
    db.commit()
    if request.url.scheme == "https" and request.headers.get("X-PulseWatch") == "dashboard":
        response.set_cookie(
            "__Host-pulsewatch", token, secure=True, httponly=True, samesite="strict", max_age=int(expires - now)
        )
        return SessionToken(access_token=None, expires_at=expires, role=cast(Role, account.role))
    return SessionToken(access_token=token, expires_at=expires, role=cast(Role, account.role))


@router.get("/session")
def resume(request: Request, db: Session = Depends(get_db)) -> SessionToken:
    token = browser_token(request)
    if not token:
        raise HTTPException(401, "Sign in required")
    account, session = _bearer(request, "Bearer " + token, db)
    return SessionToken(access_token=None, expires_at=session.expires_at, role=cast(Role, account.role))


@router.delete("/session", status_code=204)
def logout(
    request: Request,
    authorization: str | None = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    account, session = _bearer(request, authorization or "Bearer " + browser_token(request), db)
    db.delete(session)
    db.add(Audit(actor=account.name, action="DELETE /api/v1/session"))
    db.commit()
    response = Response(status_code=204)
    response.delete_cookie("__Host-pulsewatch", secure=True, httponly=True, samesite="strict")
    return response


def _account(db: Session, account_id: int) -> Account:
    account = db.get(Account, account_id, with_for_update=True)
    if not account:
        raise HTTPException(404, "User missing")
    return account


def _summary(account: Account) -> AccountSummary:
    return AccountSummary(
        id=account.id,
        name=account.name,
        role=cast(Role, account.role),
        totp=bool(account.factor),
        expires_at=account.expires_at,
    )


def _invalidate(db: Session, account_id: int) -> None:
    db.execute(delete(LoginSession).where(LoginSession.account_id == account_id))


@admin_router.post("/users", status_code=201)
def issue(user: NewUser, response: Response, db: Session = Depends(get_db)) -> IssuedKey:
    if user.name == "bootstrap":
        raise HTTPException(409, "Name taken")
    key = secrets.token_urlsafe(32)
    seed = pyotp.random_base32() if user.totp else None
    account = Account(
        name=user.name,
        role=user.role,
        digest=digest(key),
        expires_at=user.expires_at,
        factor=cipher().encrypt(seed.encode()).decode() if seed else None,
    )
    db.add(account)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Name taken") from exc
    response.headers["Cache-Control"] = "no-store"
    return IssuedKey(id=account.id, api_key=key, totp_seed=seed)


@admin_router.get("/users")
def users(db: Session = Depends(get_db)) -> list[AccountSummary]:
    return [_summary(a) for a in db.scalars(select(Account).order_by(Account.id))]


@admin_router.patch("/users/{account_id}")
def change(account_id: int, change: ChangeUser, db: Session = Depends(get_db)) -> AccountSummary:
    """Changing roles or expiry revokes all sessions. Null clears expiry."""
    account = _account(db, account_id)
    if not change.model_fields_set or ("role" in change.model_fields_set and change.role is None):
        raise HTTPException(422, "Supply role or expires_at. Role cannot be null.")
    if change.role is not None:
        account.role = change.role
    if "expires_at" in change.model_fields_set:
        account.expires_at = change.expires_at
    _invalidate(db, account_id)
    db.commit()
    return _summary(account)


@admin_router.post("/users/{account_id}/rotate")
def rotate(account_id: int, response: Response, db: Session = Depends(get_db)) -> IssuedKey:
    """Replace an API key immediately. TOTP and account expiry stay in effect."""
    account = _account(db, account_id)
    key = secrets.token_urlsafe(32)
    account.digest = digest(key)
    _invalidate(db, account_id)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return IssuedKey(id=account_id, api_key=key)


@admin_router.delete("/users/{account_id}")
def revoke(account_id: int, db: Session = Depends(get_db)) -> Revoked:
    account = _account(db, account_id)
    _invalidate(db, account_id)
    db.delete(account)
    db.commit()
    return Revoked(revoked=account_id)


@admin_router.get("/audit")
def audit(db: Session = Depends(get_db)) -> list[AuditEntry]:
    return [AuditEntry.model_validate(row) for row in db.scalars(select(Audit).order_by(Audit.id.desc()).limit(500))]


router.include_router(admin_router)
