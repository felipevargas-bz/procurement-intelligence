from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.audit.events import record
from app.security import passwords, sessions, throttle
from app.security.boundary import require_csrf, require_origin, require_proxy

router = APIRouter(prefix="/v1/auth")
LOGIN_LIMIT = 8192


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    username: str
    password: str


class Owner(BaseModel):
    id: UUID
    username: str


class SessionResponse(BaseModel):
    authenticated: bool
    csrf_token: str
    owner: Owner | None = None
    expires_at: datetime | None = None


def authenticated(owner_id: UUID, username: str, csrf: str, expiry: datetime):
    return SessionResponse(
        authenticated=True, owner=Owner(id=owner_id, username=username),
        csrf_token=csrf, expires_at=expiry,
    )


@router.get("/session", response_model=SessionResponse, response_model_exclude_none=True)
def session(request: Request, response: Response):
    with request.app.state.engine.begin() as db:
        active = sessions.find(db, request)
        if active is not None:
            return authenticated(active.owner_id, active.username, active.csrf, active.expires_at)

        preauth = sessions.find(db, request, preauth=True)
        if preauth is not None:
            return SessionResponse(authenticated=False, csrf_token=preauth.csrf)

        # Client addresses cannot be verified across all supported proxy topologies.
        throttle.reserve(db, throttle.current_bucket(), (("preauth:global", 60),))
        db.execute(text("""
            DELETE FROM owner_sessions WHERE owner_id IS NULL AND expires_at <= clock_timestamp()
        """))
        token, csrf, _ = sessions.create(db)
        sessions.set_cookie(response, request, token, preauth=True)
        return SessionResponse(authenticated=False, csrf_token=csrf)


async def bounded_login(request: Request) -> Login:
    declared = request.headers.get("Content-Length")
    if declared is not None and (not declared.isascii() or not declared.isdecimal() or len(declared) > 5):
        raise HTTPException(400, "Invalid request length")
    if declared is not None and int(declared) > LOGIN_LIMIT:
        raise HTTPException(413, "Request too large")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > LOGIN_LIMIT:
            raise HTTPException(413, "Request too large")
        body.extend(chunk)
    require_proxy(request)
    require_origin(request)
    if request.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected application/json")
    try:
        return Login.model_validate_json(bytes(body))
    except ValidationError:
        raise HTTPException(422, "Invalid login request") from None


def check_preauth(db, request: Request, *, lock: bool = False):
    preauth = sessions.find(db, request, preauth=True, lock=lock)
    if preauth is None:
        raise HTTPException(403, "Forbidden")
    require_csrf(request, preauth.csrf)
    return preauth


def verify_and_rotate(request: Request, response: Response, credentials: Login):
    engine = request.app.state.engine
    username = passwords.normalized_username(credentials.username)
    password = passwords.normalized_password(credentials.password)
    with engine.connect() as db:
        check_preauth(db, request)
        owner = db.execute(text("SELECT id, username, password_hash FROM owners")).mappings().first()
    bucket, counters = throttle.login_reservation(engine, username or "<invalid>")
    if not passwords.VERIFICATIONS.acquire(blocking=False):
        with engine.begin() as db:
            throttle.release(db, bucket, counters)
        raise HTTPException(429, "Try again later", headers={"Retry-After": "1"})
    try:
        eligible = owner is not None and owner.username == username and password is not None
        encoded_hash = owner.password_hash if eligible else request.app.state.dummy_hash
        verified = passwords.verify(encoded_hash, password or "invalid")
        replacement = (
            passwords.HASHER.hash(password)
            if eligible and verified and passwords.HASHER.check_needs_rehash(encoded_hash)
            else None
        )
    finally:
        passwords.VERIFICATIONS.release()

    if not (eligible and verified):
        with engine.begin() as db:
            record(db, "LOGIN_FAILED", request_id=request.state.request_id)
        raise HTTPException(401, "Invalid username or password")

    with engine.begin() as db:
        throttle.release(db, bucket, counters)
        current = db.execute(text("""
            SELECT password_hash FROM owners WHERE id = :id FOR UPDATE
        """), {"id": owner.id}).scalar_one_or_none()
        preauth = check_preauth(db, request, lock=True)
        if current != encoded_hash:
            raise HTTPException(401, "Invalid username or password")

        if replacement is not None:
            db.execute(text("UPDATE owners SET password_hash = :hash WHERE id = :id"),
                       {"hash": replacement, "id": owner.id})
        sessions.remove(db, preauth.token_hash)
        sessions.revoke_owner(db, owner.id)
        token, csrf, expiry = sessions.create(db, owner_id=owner.id)
        record(db, "LOGIN_SUCCEEDED", actor_id=owner.id, request_id=request.state.request_id)
    sessions.set_cookie(response, request, token)
    sessions.clear_cookie(response, request, preauth=True)
    return authenticated(owner.id, username, csrf, expiry)


@router.post(
    "/login",
    response_model=SessionResponse,
    response_model_exclude_none=True,
    openapi_extra={"requestBody": {
        "required": True,
        "content": {"application/json": {"schema": Login.model_json_schema()}},
    }},
)
async def login(request: Request, response: Response):
    credentials = await bounded_login(request)
    return await run_in_threadpool(verify_and_rotate, request, response, credentials)


def mutation_session(db, request: Request):
    require_origin(request)
    active = sessions.find(db, request, lock=True)
    if active is None:
        raise HTTPException(401, "Owner session required")
    require_csrf(request, active.csrf)
    return active


@router.post("/logout", status_code=204)
def logout(request: Request):
    with request.app.state.engine.begin() as db:
        active = mutation_session(db, request)
        sessions.remove(db, active.token_hash)
        record(db, "LOGOUT", actor_id=active.owner_id, request_id=request.state.request_id)
    response = Response(status_code=204)
    sessions.clear_cookie(response, request)
    return response


@router.post("/activity", status_code=204)
def activity(request: Request):
    with request.app.state.engine.begin() as db:
        active = mutation_session(db, request)
        sessions.touch(db, active.token_hash)
    return Response(status_code=204)
