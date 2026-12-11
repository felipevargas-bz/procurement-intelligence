from functools import partial
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.audit.events import record
from app.domain.comparison import ENGINE_VERSION, compare
from app.processing import jobs
from app.processing.worker import Context, Plan, Result, Stage, StageFailure


def store(db, context, identity, owner, result):
    db.execute(text("""
        INSERT INTO analysis_results (analysis_id, result_hash, result) VALUES (:id, :hash, :result)
    """).bindparams(bindparam("result", type_=JSONB)), {
        "id": identity, "hash": jobs.fingerprint(result), "result": result,
    })
    record(db, "ANALYSIS_COMPLETED", actor_id=owner, case_id=context.lease.case_id, resource_id=identity,
           run_id=context.lease.run_id, request_id=context.lease.request_id)


def evaluate_run(context: Context, _prior: dict):
    identity = UUID(context.lease.payload["analysis_id"])
    with context.engine.connect() as db:
        frozen = db.execute(text("""
            SELECT manifest, engine_version, input_hash, owner_id FROM analyses
            WHERE id=:id AND case_id=:case AND run_id=:run
        """), {"id": identity, "case": context.lease.case_id, "run": context.lease.run_id}).mappings().first()
    if frozen is None or frozen.engine_version != ENGINE_VERSION or jobs.fingerprint(frozen.manifest) != frozen.input_hash:
        raise StageFailure("ANALYSIS_MANIFEST_INVALID")
    result = compare(frozen.manifest)
    return Result({"result_ref": str(identity)}, partial(store, context=context, identity=identity,
                                                         owner=frozen.owner_id, result=result))


ANALYSIS_PLAN = Plan((Stage("COMPARE", ENGINE_VERSION, evaluate_run),))
