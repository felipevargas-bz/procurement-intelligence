from datetime import datetime, timedelta, timezone

from fastapi import APIRouter
from sqlalchemy import text

from app.api.common import Operation
from app.api.runs import ERRORS

router = APIRouter(prefix="/v1/system")


@router.get("/status")
def status(operation: Operation):
    now = datetime.now(timezone.utc)
    states = {row.component: row for row in operation.db.execute(text(
        "SELECT component,state,metadata,observed_at FROM runtime_status"
    )).mappings()}
    queue = operation.db.execute(text("""
        SELECT count(*) FILTER (WHERE state IN ('QUEUED','WAITING_RETRY')) AS queued,
               min(created_at) FILTER (WHERE state IN ('QUEUED','WAITING_RETRY')) AS oldest
        FROM runs
    """)).mappings().one()
    failure = operation.db.execute(text("""
        SELECT r.id, r.error_code, r.updated_at FROM runs r
        LEFT JOIN cases c ON c.id = r.case_id
        LEFT JOIN purchase_setups s ON s.id = r.setup_id
        WHERE COALESCE(c.owner_id, s.owner_id) = :owner AND r.error_code IS NOT NULL
        ORDER BY r.updated_at DESC LIMIT 1
    """), {"owner": operation.owner_id}).mappings().first()

    def visible(component):
        entry = states.get(component)
        if entry is None:
            return {"state": "Awaiting worker observation"}
        stale = entry.observed_at < now - timedelta(seconds=25)
        if stale:
            return {"state": "No recent observation"}
        return {"state": entry.state, "observed_at": entry.observed_at} | entry.metadata

    return {
        "database": "Available", "owner": operation.username,
        "worker": visible("worker") | {
            "queued": queue.queued,
            "oldest_queued_seconds": round((now - queue.oldest).total_seconds()) if queue.oldest else None,
        },
        "scanner": visible("scanner"), "parser": visible("parser"),
        "provider": visible("provider"), "storage": visible("storage"),
        "recent_failure": (dict(failure) | {"detail": ERRORS.get(failure.error_code, "Processing requires attention.")}
                           if failure else None),
    }
