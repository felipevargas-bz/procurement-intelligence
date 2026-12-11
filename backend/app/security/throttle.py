from time import time

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

WINDOW = 900


def reserve(db: Connection, bucket: int, counters: tuple[tuple[str, int], ...]):
    db.execute(text("DELETE FROM auth_throttles WHERE bucket < :previous"), {"previous": bucket - 1})
    for scope, limit in counters:
        result = db.execute(text("""
            INSERT INTO auth_throttles (scope, bucket, attempts) VALUES (:scope, :bucket, 1)
            ON CONFLICT (scope, bucket) DO UPDATE SET attempts = auth_throttles.attempts + 1
            WHERE auth_throttles.attempts < :limit
            RETURNING attempts
        """), {"scope": scope, "bucket": bucket, "limit": limit}).scalar()
        if result is None:
            remaining = max(1, min(WINDOW, (bucket + 1) * WINDOW - int(time())))
            raise HTTPException(429, "Try again later", headers={"Retry-After": str(remaining)})


def login_reservation(engine: Engine, candidate: str):
    bucket = current_bucket()
    counters = (("login:global", 20), (f"login:user:{candidate}", 5))
    with engine.begin() as db:
        reserve(db, bucket, counters)
    return bucket, counters


def release(db: Connection, bucket: int, counters: tuple[tuple[str, int], ...]):
    for scope, _ in counters:
        db.execute(text("""
            UPDATE auth_throttles SET attempts = attempts - 1
            WHERE scope = :scope AND bucket = :bucket AND attempts > 0
        """), {"scope": scope, "bucket": bucket})


def current_bucket() -> int:
    return int(time()) // WINDOW
