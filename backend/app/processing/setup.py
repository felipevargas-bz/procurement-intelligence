"""Prepare a purchase setup with the existing fenced provider worker."""

from functools import partial
from hashlib import sha256

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.budget import meter
from app.ai.evidence import TextExcerpt
from app.ai.transport import Provider, ProviderFailure
from app.domain.setup import ReviewSetup, with_quotation_fields
from app.domain.setup_records import create_comparison
from app.processing.worker import Context, Plan, Result, Stage, StageFailure


def suggest(context: Context, _previous: dict, *, provider: Provider | None):
    lease = context.lease
    parameters = {"id": lease.setup_id, "run": lease.run_id, "version": lease.payload["version"]}
    condition = "id=:id AND active_run=:run AND version=:version AND case_id IS NULL"
    with context.engine.connect() as db:
        purchase = db.execute(text(f"SELECT purchase FROM purchase_setups WHERE {condition}"), parameters).scalar()
        retained = db.execute(text("""
            SELECT p.result FROM provider_calls p JOIN runs r ON r.id=p.run_id
            WHERE r.setup_id=:id AND p.run_id IN (:run, :retained) AND p.operation='prepare_setup'
                AND p.state='COMPLETED' AND p.result IS NOT NULL
            ORDER BY p.created_at LIMIT 1
        """), parameters | {"retained": lease.payload.get("retained_run") or lease.run_id}).scalar()
    if purchase is None or lease.setup_id is None:
        raise StageFailure("VERSION_CONFLICT")
    result = retained
    if result is None:
        if provider is None:
            raise StageFailure("AI_NOT_CONFIGURED", retryable=True)
        digest = sha256(purchase.encode()).hexdigest()
        excerpt = TextExcerpt("purchase", lease.setup_id, lease.payload["version"], digest, digest, purchase)
        try:
            result = meter(context, provider, provider.prepare(
                "prepare_setup", {}, [excerpt], language=lease.payload.get("language", "en"),
                corrective=lease.payload.get("corrective", False),
            ))
        except ProviderFailure as failure:
            raise StageFailure(failure.code, retryable=failure.retry,
                               transient=failure.retry and not failure.uncertain) from None

    if lease.payload.get("confirm_priorities"):
        review = ReviewSetup.model_validate({key: result[key] for key in ReviewSetup.model_fields})
        result = result | {"description": purchase, "requirements": with_quotation_fields(
            review.requirements).model_dump(mode="json", exclude_none=True)}

    def store(db):
        saved = db.execute(text(f"""
            UPDATE purchase_setups SET proposal=:proposal, updated_at=clock_timestamp() WHERE {condition}
            RETURNING id, owner_id, currency, active_run
        """).bindparams(bindparam("proposal", type_=JSONB)), parameters | {"proposal": result})
        draft = saved.mappings().first()
        if draft is None:
            raise StageFailure("VERSION_CONFLICT")

        if lease.payload.get("direct") and not lease.payload.get("confirm_priorities"):
            review = ReviewSetup.model_validate({key: result[key] for key in ReviewSetup.model_fields})
            # Preserve the complete original request as the comparison description.
            values = review.model_dump(mode="json", exclude_none=True) | {"description": purchase}
            create_comparison(db, draft, values, owner_id=draft["owner_id"], request_id=lease.request_id, automatic=True)

    return Result({"result_ref": str(lease.setup_id)}, write=store)


def setup_plan(provider: Provider | None):
    return Plan((Stage("PREPARE_SETUP", "setup-1", partial(suggest, provider=provider)),))
