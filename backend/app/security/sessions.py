import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from fastapi import Request, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
IDLE = timedelta(minutes=30)
ABSOLUTE = timedelta(hours=8)
PREAUTH = timedelta(minutes=10)


def now() -> datetime:
    return datetime.now(timezone.utc)


def cookie_name(request: Request, *, preauth: bool = False) -> str:
    label = "preauth" if preauth else "session"
    return f"__Host-pi_{label}" if secure(request) else f"pi_{label}_dev"


def secure(request: Request) -> bool:
    return request.app.state.settings.origin.startswith("https://")


def token_hash(request: Request, *, preauth: bool = False) -> bytes | None:
    supplied = request.cookies.get(cookie_name(request, preauth=preauth), "")
    return digest(supplied) if TOKEN.fullmatch(supplied) else None


def digest(value: str) -> bytes:
    return sha256(value.encode("ascii")).digest()


def find(db: Connection, request: Request, *, preauth: bool = False, lock: bool = False):
    hashed = token_hash(request, preauth=preauth)
    if hashed is None:
        return None
    owner_filter = "AND s.owner_id IS NULL" if preauth else "AND s.owner_id IS NOT NULL"
    idle_filter = "" if preauth else "AND s.last_activity > clock_timestamp() - interval '30 minutes'"
    lock_clause = "FOR UPDATE OF s" if lock else ""
    return db.execute(text(f"""
        SELECT s.token_hash, s.owner_id, s.csrf, s.last_activity, s.expires_at, o.username
        FROM owner_sessions s LEFT JOIN owners o ON o.id = s.owner_id
        WHERE s.token_hash = :hashed AND s.expires_at > clock_timestamp()
        {owner_filter} {idle_filter} {lock_clause}
    """), {"hashed": hashed}).mappings().first()


def create(db: Connection, *, owner_id: UUID | None = None):
    token, csrf = token_urlsafe(32), token_urlsafe(32)
    expires = now() + (ABSOLUTE if owner_id else PREAUTH)
    db.execute(text("""
        INSERT INTO owner_sessions (token_hash, csrf, owner_id, expires_at)
        VALUES (:token_hash, :csrf, :owner_id, :expires)
    """), {"token_hash": digest(token), "csrf": csrf, "owner_id": owner_id, "expires": expires})
    return token, csrf, expires


def remove(db: Connection, hashed: bytes):
    db.execute(text("DELETE FROM owner_sessions WHERE token_hash = :hashed"), {"hashed": hashed})


def revoke_owner(db: Connection, owner_id: UUID):
    db.execute(text("DELETE FROM owner_sessions WHERE owner_id = :owner_id"), {"owner_id": owner_id})


def touch(db: Connection, hashed: bytes):
    db.execute(text("""
        UPDATE owner_sessions SET last_activity = clock_timestamp()
        WHERE token_hash = :hashed AND last_activity <= clock_timestamp() - interval '1 minute'
    """), {"hashed": hashed})


def set_cookie(response: Response, request: Request, value: str, *, preauth: bool = False):
    duration = PREAUTH if preauth else ABSOLUTE
    response.set_cookie(
        cookie_name(request, preauth=preauth), value, max_age=int(duration.total_seconds()),
        path="/", secure=secure(request), httponly=True, samesite="lax",
    )


def clear_cookie(response: Response, request: Request, *, preauth: bool = False):
    response.delete_cookie(
        cookie_name(request, preauth=preauth), path="/",
        secure=secure(request), httponly=True, samesite="lax",
    )
