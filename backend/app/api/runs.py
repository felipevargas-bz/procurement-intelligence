from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import text

from app.api.cases import case_row
from app.api.common import Idempotency, Operation, idempotent_response
from app.audit.events import record
from app.processing import jobs

router = APIRouter(prefix="/v1/runs")
SCAN_RECOVERY = {"SCAN_UNAVAILABLE", "SCAN_SIGNATURES_STALE", "SCAN_INCONCLUSIVE", "ATTEMPTS_EXHAUSTED"}
ERRORS = {
    "AI_NOT_CONFIGURED": "AI assistance is unavailable. Your original input is saved.",
    "AI_NO_PROPOSAL": "AI did not return a usable proposal. Your original input is saved.",
    "AI_OUTPUT_INVALID": "AI returned details that could not be verified. Your original input is saved.",
    "AI_PROVIDER_REJECTED": "The AI provider rejected the request. Your original input is saved.",
    "AI_PROVIDER_ACCESS_DENIED": "The AI provider denied access. Check project access and the configured credential.",
    "AI_MODEL_UNAVAILABLE": "The AI provider could not find the configured model.",
    "PROVIDER_TEMPORARILY_UNAVAILABLE": "The AI provider is temporarily unavailable. Try again later.",
    "PROVIDER_UNAVAILABLE": "The application could not connect to the AI provider.",
    "RUN_RECOVERY_LIMIT": "The recovery limit was reached. Inspect the worker before submitting more work.",
    "PROVIDER_OUTCOME_UNKNOWN": "The provider did not confirm the outcome.",
    "PROVIDER_RATE_LIMITED": "Wait for the provider quota to recover before submitting again.",
    "ATTEMPTS_EXHAUSTED": "The processing attempt limit was reached.",
    "UNSUPPORTED_RUN_KIND": "This worker does not support the requested operation.",
    "UNEXPECTED_STAGE_ERROR": "This stage failed unexpectedly.",
    "LEASE_EXPIRED": "The previous worker did not renew its lease.",
    "FX_UNAVAILABLE": "The official exchange-rate feed is unavailable.",
    "FX_STALE": "The exchange-rate provider did not supply a current reference date.",
    "FX_INVALID_RESPONSE": "The official provider did not return a valid exchange rate.",
    "SCAN_REQUIRED": "The document must pass a fresh antivirus scan before parsing.",
    "SCAN_UNAVAILABLE": "Restore the antivirus scanner to resume processing.",
    "SCAN_SIGNATURES_STALE": "Update the antivirus signatures before processing this file.",
    "SCAN_INCONCLUSIVE": "The antivirus scanner could not verify the entire file.",
    "MALWARE_DETECTED": "The antivirus scanner quarantined this file.",
    "PARSER_BUSY": "The offline parser is finishing its previous job.",
    "PARSER_TIMEOUT": "The offline parser exceeded its time limit.",
    "PARSER_UNAVAILABLE": "The offline parser has not released its current job.",
    "PARSE_LIMIT_EXCEEDED": "The file exceeded a parser page, image or output limit.",
    "PARSE_ENCRYPTED_PDF": "Provide an unencrypted copy of the PDF.",
    "PARSE_INVALID_DOCUMENT": "The file could not be decoded.",
    "PARSER_OUTPUT_INVALID": "The parser output failed its integrity checks.",
    "CHECKPOINT_INVALID": "A saved stage output could not be reused.",
}


def read_run(operation: Operation, run_id: UUID, *, lock: bool = False):
    qualified = ", ".join(f"r.{column.strip()}" for column in jobs.VISIBLE.split(","))
    lock_clause = "FOR UPDATE OF r" if lock else ""
    row = operation.db.execute(text(f"""
        SELECT {qualified}
        FROM runs r LEFT JOIN cases c ON c.id = r.case_id
        LEFT JOIN purchase_setups s ON s.id = r.setup_id
        WHERE r.id = :id AND COALESCE(c.owner_id, s.owner_id) = :owner_id {lock_clause}
    """), {"id": run_id, "owner_id": operation.owner_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Run not found")
    return dict(row)


def pasted_capture(operation, row):
    return row["kind"] == "MANUAL_CAPTURE" and operation.db.execute(text("""
        SELECT kind='MANUAL_TEXT' FROM sources WHERE id=:id
    """), {"id": row["source_id"]}).scalar()



def public_run(operation: Operation, row: dict):
    stage = operation.db.execute(text("""
        SELECT stage FROM run_events WHERE run_id = :id AND stage IS NOT NULL ORDER BY sequence DESC LIMIT 1
    """), {"id": row["id"]}).scalar()
    error = row.pop("error_code")
    extraction = None
    if row["kind"] in {"FILE_CAPTURE", "MANUAL_CAPTURE"}:
        extraction = operation.db.execute(text("""
            SELECT output->>'extraction_status' FROM run_attempts
            WHERE run_id=:id AND stage='EXTRACT' AND state IN ('SUCCEEDED','SKIPPED','FAILED')
            ORDER BY attempt DESC LIMIT 1
        """), {"id": row["id"]}).scalar()
    retry = row.pop("retryable") and row["state"] == "FAILED" and not pasted_capture(operation, row)
    can_rescan = row["kind"] == "FILE_CAPTURE" and row["state"] == "FAILED" and (
        error in SCAN_RECOVERY and stage == "SCAN"
    )
    return row | {
        "stage": stage,
        "extraction_status": extraction,
        "error": {"code": error, "detail": ERRORS.get(error, "Processing requires attention.")} if error else None,
        "allowed_actions": (
            ["cancel"] if row["state"] in jobs.CANCELLABLE else ["retry"] if retry else ["rescan"] if can_rescan else []
        ),
    }


@router.get("/{run_id}")
def details(run_id: UUID, operation: Operation):
    return public_run(operation, read_run(operation, run_id))


@router.get("/{run_id}/events")
def events(
    run_id: UUID, operation: Operation,
    after_sequence: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
):
    read_run(operation, run_id)
    rows = operation.db.execute(text("""
        SELECT sequence, event, state, stage, error_code, created_at FROM run_events
        WHERE run_id = :id AND sequence > :after ORDER BY sequence LIMIT 101
    """), {"id": run_id, "after": after_sequence}).mappings().all()
    return {"items": [dict(row) for row in rows[:100]], "has_more": len(rows) > 100}


@router.post("/{run_id}/cancel")
def cancel(run_id: UUID, operation: Operation, request: Request):
    row = read_run(operation, run_id, lock=True)
    replay = Idempotency.from_request(operation, request, {})
    if replay and (previous := replay.replay()):
        return previous
    if row["state"] == "CANCELLED":
        return idempotent_response(replay, public_run(operation, row), status=200)
    if row["state"] not in jobs.CANCELLABLE:
        raise HTTPException(409, "This run cannot be cancelled")
    operation.db.execute(text("""
        UPDATE runs SET state = 'CANCELLED', generation = generation + 1,
            cancel_requested_at = clock_timestamp(), lease_owner = NULL, lease_expires_at = NULL
        WHERE id = :id
    """), {"id": run_id})
    operation.db.execute(text("""
        UPDATE run_attempts SET state = 'FAILED', error_code = 'CANCELLED', completed_at = clock_timestamp()
        WHERE run_id = :id AND state = 'RUNNING'
    """), {"id": run_id})
    jobs.event(operation.db, run_id, "CANCELLED")
    record(operation.db, "RUN_CANCELLED", actor_id=operation.owner_id, case_id=row["case_id"],
           run_id=run_id, request_id=operation.request_id)
    return idempotent_response(replay, public_run(operation, read_run(operation, run_id)), status=200)


@router.post("/{run_id}/retry", status_code=202)
def retry(run_id: UUID, operation: Operation, request: Request):
    operation.db.execute(text("SELECT pg_advisory_xact_lock(747402)"))
    row = read_run(operation, run_id, lock=True)
    replay = Idempotency.from_request(operation, request, {})
    if replay and (previous := replay.replay()):
        return previous
    if row["state"] != "FAILED" or not row["retryable"] or pasted_capture(operation, row):
        raise HTTPException(409, "This run cannot be restarted")
    count = operation.db.execute(text("""
        SELECT count(*) FROM runs WHERE state IN ('QUEUED','RUNNING','WAITING_RETRY')
    """)).scalar_one()
    if count >= jobs.MAX_QUEUE:
        raise HTTPException(429, "The processing queue is full")
    operation.db.execute(text("""
        UPDATE runs SET state = 'QUEUED', generation = generation + 1,
            next_attempt_at = clock_timestamp(), error_code = NULL, retryable = false
        WHERE id = :id
    """), {"id": run_id})
    jobs.event(operation.db, run_id, "RETRY_REQUESTED")
    record(operation.db, "RUN_RETRIED", actor_id=operation.owner_id, case_id=row["case_id"],
           run_id=run_id, request_id=operation.request_id)
    return idempotent_response(replay, {
        "run_id": run_id, "state": "QUEUED", "resource_id": row["source_id"] or run_id,
        "status_url": f"/api/runs/{run_id}",
    }, status=202)


@router.post("/{run_id}/rescan", status_code=202)
def rescan(run_id: UUID, operation: Operation, request: Request):
    original = read_run(operation, run_id, lock=True)
    replay = Idempotency.from_request(operation, request, {})
    if replay and (saved := replay.replay()):
        return saved
    if "rescan" not in public_run(operation, dict(original))["allowed_actions"]:
        raise HTTPException(409, "This source is not eligible for another scan")
    case = case_row(operation, original["case_id"])
    if case["archived"]:
        raise HTTPException(409, "Reopen the case before rescanning")
    source = operation.db.execute(text("""
        SELECT s.current_revision, v.scan_state FROM sources s JOIN source_revisions v
        ON v.source_id=s.id AND v.number=s.current_revision
        WHERE s.id=:id AND s.case_id=:case AND s.kind='FILE' FOR UPDATE OF v
    """), {"id": original["source_id"], "case": original["case_id"]}).mappings().first()
    if source is None or source.scan_state != "BLOCKED":
        raise HTTPException(409, "This source already has an active scan or another disposition")
    try:
        identity = jobs.enqueue(
            operation.db, case_id=original["case_id"], source_id=original["source_id"], kind="FILE_CAPTURE",
            request_id=operation.request_id,
            payload={"source_revision": source.current_revision, "requirements_number": case["requirement_number"]},
        )
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None
    operation.db.execute(text("""
        UPDATE source_revisions SET scan_state='PENDING' WHERE source_id=:id AND number=:number
    """), {"id": original["source_id"], "number": source.current_revision})
    record(operation.db, "SOURCE_RESCAN_REQUESTED", actor_id=operation.owner_id, case_id=original["case_id"],
           resource_id=original["source_id"], run_id=identity, request_id=operation.request_id)
    return idempotent_response(replay, {
        "run_id": identity, "state": "QUEUED", "resource_id": original["source_id"],
        "status_url": f"/api/runs/{identity}",
    }, status=202)
