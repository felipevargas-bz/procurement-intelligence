"""PostgreSQL job transitions. Callers own all transaction boundaries."""

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection

MAX_QUEUE = 64
MAX_ATTEMPTS = 3
MAX_CLAIMS = 24
LEASE_SECONDS = 90
CANCELLABLE = frozenset({"QUEUED", "RUNNING", "WAITING_RETRY", "WAITING_REVIEW"})
VISIBLE = ("id, kind, case_id, source_id, state, attempt_count, result_ref, "
           "error_code, retryable, sequence, created_at, updated_at")


class LeaseLost(RuntimeError):
    pass


class QueueFull(RuntimeError):
    pass


@dataclass(frozen=True)
class Lease:
    run_id: UUID
    worker_id: UUID
    generation: int
    kind: str
    case_id: UUID | None
    source_id: UUID | None
    fingerprint: str
    payload: dict
    request_id: UUID | None
    setup_id: UUID | None = None

    def fence(self) -> dict:
        return {"id": self.run_id, "owner": self.worker_id, "generation": self.generation}


@dataclass(frozen=True)
class Attempt:
    lease: Lease
    stage: str
    version: str
    fingerprint: str
    number: int

    def values(self) -> dict:
        return {
            "id": self.lease.run_id, "stage": self.stage, "version": self.version,
            "fingerprint": self.fingerprint, "number": self.number,
            "generation": self.lease.generation,
        }


def fingerprint(value) -> str:
    canonical = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode()).hexdigest()


def event(db: Connection, run_id: UUID, label: str, *, stage: str | None = None, error: str | None = None):
    db.execute(text("""
        WITH updated AS (
            UPDATE runs SET sequence = sequence + 1, updated_at = clock_timestamp()
            WHERE id = :id RETURNING id, sequence, state
        )
        INSERT INTO run_events (run_id, sequence, event, state, stage, error_code)
        SELECT id, sequence, :label, state, :stage, :error FROM updated
    """), {"id": run_id, "label": label, "stage": stage, "error": error})


def enqueue(
    db: Connection, *, case_id: UUID | None, kind: str, payload: dict,
    setup_id: UUID | None = None,
    request_id: UUID | None = None, source_id: UUID | None = None,
    waiting_review: bool = False, result_ref: UUID | None = None,
) -> UUID:
    # Serialize admissions so concurrent callers cannot overrun the queue limit.
    db.execute(text("SELECT pg_advisory_xact_lock(747402)"))
    active = db.execute(text("""
        SELECT count(*) FROM runs WHERE state IN ('QUEUED','RUNNING','WAITING_RETRY')
    """)).scalar_one()
    if not waiting_review and active >= MAX_QUEUE:
        raise QueueFull
    run_id = uuid4()
    db.execute(text("""
        INSERT INTO runs (id, case_id, setup_id, source_id, kind, request_id, input, input_fingerprint, state, result_ref)
        VALUES (:id, :case_id, :setup_id, :source_id, :kind, :request_id, :payload, :fingerprint, :state, :result_ref)
    """).bindparams(bindparam("payload", type_=JSONB)), {
        "id": run_id, "case_id": case_id, "setup_id": setup_id, "source_id": source_id, "kind": kind,
        "request_id": request_id, "payload": payload, "fingerprint": fingerprint(payload),
        "state": "WAITING_REVIEW" if waiting_review else "QUEUED", "result_ref": result_ref,
    })
    event(db, run_id, "REVIEW_REQUIRED" if waiting_review else "QUEUED")
    return run_id


def claim(db: Connection, worker_id: UUID, *, lease_seconds: int = LEASE_SECONDS) -> Lease | None:
    row = db.execute(text("""
        WITH candidate AS (
            SELECT id, state, attempt_count FROM runs
            WHERE (state IN ('QUEUED','WAITING_RETRY') AND next_attempt_at <= clock_timestamp())
               OR (state = 'RUNNING' AND lease_expires_at <= clock_timestamp())
            ORDER BY next_attempt_at, created_at, id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE runs AS r SET state = CASE WHEN candidate.attempt_count >= :max_claims THEN 'FAILED' ELSE 'RUNNING' END,
            generation = r.generation + 1, attempt_count = r.attempt_count + 1,
            lease_owner = CASE WHEN candidate.attempt_count >= :max_claims THEN NULL ELSE CAST(:owner AS uuid) END,
            lease_expires_at = CASE WHEN candidate.attempt_count >= :max_claims THEN NULL
                ELSE clock_timestamp() + make_interval(secs => :ttl) END,
            error_code = CASE WHEN candidate.attempt_count >= :max_claims THEN 'RUN_RECOVERY_LIMIT' ELSE NULL END,
            retryable = false, updated_at = clock_timestamp()
        FROM candidate
        WHERE r.id = candidate.id
        RETURNING r.id, r.generation, r.kind, r.case_id, r.source_id, r.input_fingerprint,
                  r.input, r.request_id, r.setup_id, r.state, candidate.state AS previous_state
    """), {"owner": worker_id, "ttl": lease_seconds, "max_claims": MAX_CLAIMS}).mappings().first()
    if row is None:
        return None
    if row.previous_state == "RUNNING":
        db.execute(text("""
            UPDATE run_attempts SET state = 'FAILED', error_code = 'LEASE_EXPIRED', completed_at = clock_timestamp()
            WHERE run_id = :id AND state = 'RUNNING'
        """), {"id": row.id})
    if row.state == "FAILED":
        event(db, row.id, "FAILED", error="RUN_RECOVERY_LIMIT")
        return None
    event(db, row.id, "LEASE_RECOVERED" if row.previous_state == "RUNNING" else "CLAIMED")
    return Lease(row.id, worker_id, row.generation, row.kind, row.case_id, row.source_id,
                 row.input_fingerprint, row.input, row.request_id, row.setup_id)


FENCE = ("id = :id AND generation = :generation AND lease_owner = :owner "
         "AND state = 'RUNNING' AND lease_expires_at > clock_timestamp()")


def require_lease(db: Connection, lease: Lease):
    if db.execute(text(f"SELECT id FROM runs WHERE {FENCE} FOR UPDATE"), lease.fence()).scalar() is None:
        raise LeaseLost


def heartbeat(db: Connection, lease: Lease):
    result = db.execute(text(f"""
        UPDATE runs SET lease_expires_at = clock_timestamp() + make_interval(secs => :ttl)
        WHERE {FENCE}
    """), lease.fence() | {"ttl": LEASE_SECONDS})
    if result.rowcount != 1:
        raise LeaseLost


def checkpoint(db: Connection, lease: Lease, stage: str, stamp: str, version: str):
    require_lease(db, lease)
    return db.execute(text("""
        SELECT output, output_hash FROM run_attempts
        WHERE run_id = :id AND stage = :stage AND input_fingerprint = :stamp
          AND processor_version = :version AND state IN ('SUCCEEDED','SKIPPED','NOT_APPLICABLE')
    """), {"id": lease.run_id, "stage": stage, "stamp": stamp, "version": version}).mappings().first()


def start(db: Connection, lease: Lease, stage: str, stamp: str, version: str) -> Attempt | None:
    require_lease(db, lease)
    key = {"id": lease.run_id, "stage": stage, "fingerprint": stamp, "version": version}
    count = db.execute(text("""
        SELECT COALESCE(max(attempt), 0) FROM run_attempts
        WHERE run_id = :id AND stage = :stage AND input_fingerprint = :fingerprint AND processor_version = :version
    """), key).scalar_one()
    if count >= MAX_ATTEMPTS:
        return None
    attempt = Attempt(lease, stage, version, stamp, count + 1)
    db.execute(text("""
        INSERT INTO run_attempts (run_id, stage, input_fingerprint, processor_version, attempt, generation, state)
        VALUES (:id, :stage, :fingerprint, :version, :number, :generation, 'RUNNING')
    """), attempt.values())
    event(db, lease.run_id, "STAGE_STARTED", stage=stage)
    return attempt


ATTEMPT = ("run_id = :id AND stage = :stage AND input_fingerprint = :fingerprint "
           "AND processor_version = :version AND attempt = :number "
           "AND generation = :generation AND state = 'RUNNING'")


def complete(
    db: Connection, attempt: Attempt, output: dict, *, state: Literal["SUCCEEDED", "SKIPPED", "NOT_APPLICABLE"] = "SUCCEEDED",
):
    require_lease(db, attempt.lease)
    result = db.execute(text(f"""
        UPDATE run_attempts SET state = :state, output = :output, output_hash = :hash, completed_at = clock_timestamp()
        WHERE {ATTEMPT}
    """).bindparams(bindparam("output", type_=JSONB)),
        attempt.values() | {"state": state, "output": output, "hash": fingerprint(output)})
    if result.rowcount != 1:
        raise LeaseLost
    event(db, attempt.lease.run_id, "STAGE_" + state, stage=attempt.stage)


def fail_attempt(db: Connection, attempt: Attempt, code: str):
    require_lease(db, attempt.lease)
    result = db.execute(text(f"""
        UPDATE run_attempts SET state = 'FAILED', error_code = :code, completed_at = clock_timestamp()
        WHERE {ATTEMPT}
    """), attempt.values() | {"code": code})
    if result.rowcount != 1:
        raise LeaseLost
    event(db, attempt.lease.run_id, "STAGE_FAILED", stage=attempt.stage, error=code)


def finish(
    db: Connection, lease: Lease, state: str, *, result_ref: UUID | None = None,
    error: str | None = None, retryable: bool = False, delay: float = 0,
):
    result = db.execute(text(f"""
        UPDATE runs SET state = :state, result_ref = :result, error_code = :error,
            retryable = :retryable, lease_owner = NULL, lease_expires_at = NULL,
            next_attempt_at = clock_timestamp() + make_interval(secs => :delay)
        WHERE {FENCE}
    """), lease.fence() | {
        "state": state, "result": result_ref, "error": error, "retryable": retryable, "delay": delay,
    })
    if result.rowcount != 1:
        raise LeaseLost
    event(db, lease.run_id, state, error=error)


def invalidate_checkpoint(db: Connection, lease: Lease, stage: str, stamp: str, version: str):
    require_lease(db, lease)
    db.execute(text("""
        UPDATE run_attempts SET state = 'FAILED', error_code = 'CHECKPOINT_INVALID'
        WHERE run_id = :id AND stage = :stage AND input_fingerprint = :stamp
          AND processor_version = :version AND state IN ('SUCCEEDED','SKIPPED','NOT_APPLICABLE')
    """), {"id": lease.run_id, "stage": stage, "stamp": stamp, "version": version})
    event(db, lease.run_id, "CHECKPOINT_INVALID", stage=stage, error="CHECKPOINT_INVALID")
