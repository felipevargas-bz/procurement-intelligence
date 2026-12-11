"""Run inside the isolated API container with its ordinary worker stopped."""

from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from uuid import uuid4

from sqlalchemy import text

from app.audit.events import record
from app.config import database_url
from app.db import connect
from app.processing import jobs
from app.processing.worker import Plan, Result, Stage, StageFailure, work_once


def expire(db, run_id):
    db.execute(text("UPDATE runs SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = :id"),
               {"id": run_id})


def crash_at_checkpoint():
    import os

    def crash(_context, outputs):
        assert outputs["FIRST"]["marker"] == "saved"
        os._exit(71)

    engine = connect(database_url())
    work_once(engine, uuid4(), {
        "SYNTHETIC_CRASH": Plan((
            Stage("FIRST", "v1", lambda *_: Result({"marker": "saved"})),
            Stage("SECOND", "v1", crash),
        )),
    })


def run():
    engine = connect(database_url())
    with engine.begin() as db:
        case = db.execute(text("SELECT id, owner_id FROM cases ORDER BY created_at LIMIT 1")).mappings().one()
        run_id = jobs.enqueue(db, case_id=case.id, kind="SYNTHETIC_FENCE", payload={"sample": "safe"})

    def overlapping_claim():
        with engine.begin() as second:
            return jobs.claim(second, uuid4())

    with engine.begin() as first:
        stale = jobs.claim(first, uuid4())
        assert stale.run_id == run_id
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(overlapping_claim).result(timeout=3) is None
        attempt = jobs.start(first, stale, "FIRST", jobs.fingerprint("safe"), "v1")
        assert attempt.number == 1
    with engine.begin() as db:
        expire(db, run_id)
    with engine.begin() as db:
        current = jobs.claim(db, uuid4())
        assert current.run_id == stale.run_id and current.generation > stale.generation
        try:
            jobs.complete(db, attempt, {"stale": True})
        except jobs.LeaseLost:
            pass
        else:
            raise AssertionError("A stale worker wrote a checkpoint")
        jobs.finish(db, current, "SUCCEEDED")
        timeline = db.execute(text("SELECT sequence, event FROM run_events WHERE run_id = :id ORDER BY sequence"),
                              {"id": run_id}).all()
        assert [row.sequence for row in timeline] == list(range(1, len(timeline) + 1))
        assert [row.event for row in timeline] == [
            "QUEUED", "CLAIMED", "STAGE_STARTED", "LEASE_RECOVERED", "SUCCEEDED",
        ]

    with engine.begin() as db:
        crash_id = jobs.enqueue(db, case_id=case.id, kind="SYNTHETIC_CRASH", payload={})
    ctx = get_context("fork")
    process = ctx.Process(target=crash_at_checkpoint)
    process.start()
    process.join(timeout=10)
    if process.is_alive():
        process.terminate()
        process.join(timeout=3)
        raise AssertionError("Synthetic crash process did not exit")
    assert process.exitcode == 71

    with engine.begin() as db:
        expire(db, crash_id)

    def forbidden_replay(_context, _outputs):
        raise AssertionError("A saved checkpoint was executed again")

    def resume(_context, outputs):
        assert outputs["FIRST"] == {"marker": "saved"}
        return Result({"marker": "resumed"})

    assert work_once(engine, uuid4(), {
        "SYNTHETIC_CRASH": Plan((
            Stage("FIRST", "v1", forbidden_replay),
            Stage("SECOND", "v1", resume),
        )),
    })
    with engine.begin() as db:
        state = db.execute(text("SELECT state FROM runs WHERE id = :id"), {"id": crash_id}).scalar_one()
        assert state == "SUCCEEDED"
        stages = db.execute(text("""
            SELECT stage, attempt, state FROM run_attempts WHERE run_id = :id ORDER BY stage, attempt
        """), {"id": crash_id}).all()
        assert stages == [("FIRST", 1, "SUCCEEDED"), ("SECOND", 1, "FAILED"), ("SECOND", 2, "SUCCEEDED")]

    with engine.begin() as db:
        retry_id = jobs.enqueue(db, case_id=case.id, kind="SYNTHETIC_RETRY", payload={})

    def transient_failure(_context, _outputs):
        raise StageFailure("SYNTHETIC_TRANSIENT", transient=True)

    handlers = {"SYNTHETIC_RETRY": Plan((Stage("ONE", "v1", transient_failure),))}
    for index in range(3):
        assert work_once(engine, uuid4(), handlers)
        with engine.begin() as db:
            state, eligible = db.execute(text("SELECT state, retryable FROM runs WHERE id = :id"),
                                         {"id": retry_id}).one()
            assert (state, eligible) == (("WAITING_RETRY", True) if index < 2 else ("FAILED", False))
            db.execute(text("UPDATE runs SET next_attempt_at = now() WHERE id = :id"), {"id": retry_id})
    assert not work_once(engine, uuid4(), handlers)

    rolled_back = uuid4()
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO cases (id, owner_id, title, description, comparison_currency)
                VALUES (:id, :owner, 'Rollback probe', '', 'USD')
            """), {"id": rolled_back, "owner": case.owner_id})
            record(db, "CASE_CREATED", actor_id=case.owner_id, case_id=rolled_back)
            raise RuntimeError("Synthetic transaction rollback")
    except RuntimeError:
        pass
    with engine.connect() as db:
        assert db.execute(text("SELECT count(*) FROM cases WHERE id = :id"), {"id": rolled_back}).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM audit_events WHERE case_id = :id"),
                          {"id": rolled_back}).scalar_one() == 0
    print("Concurrent claim, fenced completion, restart from checkpoint, bounded retry and atomic audit passed.")


if __name__ == "__main__":
    run()
