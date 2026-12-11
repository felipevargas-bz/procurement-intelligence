import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection


def record(
    connection: Connection, action: str, *, actor_id: UUID | None = None,
    case_id: UUID | None = None, resource_id: UUID | None = None,
    run_id: UUID | None = None, request_id: UUID | None = None,
    metadata: dict | None = None,
):
    connection.execute(text("""
        INSERT INTO audit_events (actor_id, action, case_id, resource_id, run_id, request_id, metadata)
        VALUES (:actor_id, :action, :case_id, :resource_id, :run_id, :request_id, CAST(:metadata AS jsonb))
    """), {
        "actor_id": actor_id, "action": action, "case_id": case_id,
        "resource_id": resource_id, "run_id": run_id, "request_id": request_id,
        "metadata": json.dumps(metadata or {}),
    })
