"""Run handlers perform external work outside the fenced write transaction."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
from random import uniform
import re
from threading import Event, Thread
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from app.processing import jobs

SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


def log(event: str, *, lease: jobs.Lease | None = None, code: str | None = None):
    values = {"event": event}
    if lease is not None:
        values.update(run_id=str(lease.run_id), request_id=str(lease.request_id) if lease.request_id else None)
    if code:
        values["code"] = code
    print(json.dumps(values), flush=True)


class StageFailure(RuntimeError):
    def __init__(
        self, code: str, *, transient: bool = False, retryable: bool = False, quarantined: bool = False,
        write: Callable[[Connection], None] | None = None,
    ):
        self.code = code if SAFE_CODE.fullmatch(code) else "STAGE_FAILED"
        self.transient = transient
        self.retryable = retryable or transient
        self.quarantined = quarantined
        self.write = write


@dataclass(frozen=True)
class Context:
    engine: Engine
    lease: jobs.Lease

    def ensure_active(self):
        with self.engine.begin() as db:
            jobs.require_lease(db, self.lease)


@dataclass(frozen=True)
class Result:
    output: dict
    write: Callable[[Connection], None] | None = None
    state: Literal["SUCCEEDED", "SKIPPED", "NOT_APPLICABLE"] = "SUCCEEDED"


def valid_record(_context: Context, _output: dict) -> bool:
    return True


@dataclass(frozen=True)
class Stage:
    name: str
    version: str
    run: Callable[[Context, dict], Result]
    valid: Callable[[Context, dict], bool] = valid_record


@dataclass(frozen=True)
class Plan:
    stages: tuple[Stage, ...]
    review: bool = False


def keep_lease(context: Context, stop: Event, lost: Event):
    while not stop.wait(15):
        try:
            with context.engine.begin() as db:
                jobs.heartbeat(db, context.lease)
        except (SQLAlchemyError, jobs.LeaseLost):
            lost.set()
            return


def failure(context: Context, attempt: jobs.Attempt, error: StageFailure):
    remaining = attempt.number < jobs.MAX_ATTEMPTS
    automatic = error.transient and remaining and not error.quarantined
    state = "QUARANTINED" if error.quarantined else "WAITING_RETRY" if automatic else "FAILED"
    delay = min(60, 2**attempt.number + uniform(0, 1)) if automatic else 0
    with context.engine.begin() as db:
        jobs.fail_attempt(db, attempt, error.code)
        if error.write is not None:
            error.write(db)
        jobs.finish(db, context.lease, state, error=error.code,
                    retryable=error.retryable and remaining and not error.quarantined, delay=delay)
    log("stage_failure", lease=context.lease, code=error.code)


def advance(context: Context, plan: Plan, lost: Event):
    lease = context.lease
    outputs: dict[str, dict] = {}
    result_ref: UUID | None = None
    review = plan.review
    for stage in plan.stages:
        stamp = jobs.fingerprint({"input": lease.fingerprint, "previous": outputs})
        with context.engine.begin() as db:
            saved = jobs.checkpoint(db, lease, stage.name, stamp, stage.version)
        if saved is not None:
            valid = saved.output_hash == jobs.fingerprint(saved.output) and stage.valid(context, saved.output)
            if valid:
                outputs[stage.name] = saved.output
                review = review or bool(saved.output.get("review_required"))
                if saved.output.get("result_ref"):
                    result_ref = UUID(saved.output["result_ref"])
                continue
            with context.engine.begin() as db:
                jobs.invalidate_checkpoint(db, lease, stage.name, stamp, stage.version)

        with context.engine.begin() as db:
            attempt = jobs.start(db, lease, stage.name, stamp, stage.version)
            if attempt is None:
                jobs.finish(db, lease, "FAILED", error="ATTEMPTS_EXHAUSTED")
                return
        try:
            if lost.is_set():
                raise jobs.LeaseLost
            context.ensure_active()
            result = stage.run(context, outputs)
            if lost.is_set():
                raise jobs.LeaseLost
            with context.engine.begin() as db:
                jobs.require_lease(db, lease)
                if result.write is not None:
                    result.write(db)
                jobs.complete(db, attempt, result.output, state=result.state)
        except StageFailure as error:
            return failure(context, attempt, error)
        except (jobs.LeaseLost, SQLAlchemyError):
            raise
        except Exception:
            return failure(context, attempt, StageFailure("UNEXPECTED_STAGE_ERROR"))
        outputs[stage.name] = result.output
        review = review or bool(result.output.get("review_required"))
        if result.output.get("result_ref"):
            result_ref = UUID(result.output["result_ref"])
    with context.engine.begin() as db:
        jobs.finish(db, lease, "WAITING_REVIEW" if review else "SUCCEEDED", result_ref=result_ref)


def work_once(engine: Engine, worker_id: UUID, handlers: Mapping[str, Plan]) -> bool:
    with engine.begin() as db:
        lease = jobs.claim(db, worker_id)
    if lease is None:
        return False
    plan = handlers.get(lease.kind)
    if plan is None:
        with engine.begin() as db:
            jobs.finish(db, lease, "FAILED", error="UNSUPPORTED_RUN_KIND")
        return True

    context = Context(engine, lease)
    stop, lost = Event(), Event()
    heartbeat = Thread(target=keep_lease, args=(context, stop, lost), daemon=True)
    heartbeat.start()
    try:
        advance(context, plan, lost)
    except jobs.LeaseLost:
        log("lease_lost", lease=lease, code="LEASE_LOST")
    finally:
        stop.set()
        heartbeat.join()
    return True


def run_worker(engine: Engine, stop: Event, handlers: Mapping[str, Plan]):
    worker = uuid4()
    while not stop.is_set():
        try:
            if work_once(engine, worker, handlers):
                continue
        except SQLAlchemyError:
            log("worker_database_unavailable", code="DATABASE_UNAVAILABLE")
        except jobs.LeaseLost:
            log("lease_lost", code="LEASE_LOST")
        stop.wait(2)
