"""Persist a comparison and its first requirement revision in the caller's transaction."""

from uuid import uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.audit.events import record
from app.domain.rules import RuleSet
from app.domain.setup import with_quotation_fields


def create_comparison(db, draft, values, *, owner_id, request_id, automatic=False):
    # Both callers lock the setup before creating the case.
    if automatic:
        requirements = with_quotation_fields(RuleSet.model_validate(values["requirements"]))
        values = values | {"requirements": requirements.model_dump(mode="json", exclude_none=True)}
    reason = "Created with AI at the owner's request" if automatic else "Owner confirmed purchase setup"
    event = "PURCHASE_SETUP_CREATED_WITH_AI" if automatic else "PURCHASE_SETUP_CONFIRMED"
    case_id, requirement_id = uuid4(), uuid4()
    db.execute(text("""
        INSERT INTO cases (id,owner_id,title,description,comparison_currency)
        VALUES (:id,:owner,:title,:description,:currency)
    """), {"id": case_id, "owner": owner_id, "title": values["title"],
           "description": values["description"], "currency": draft["currency"]})
    db.execute(text("""
        INSERT INTO requirement_revisions (id,case_id,number,definition,reason)
        VALUES (:id,:case_id,1,:requirements, :reason)
    """).bindparams(bindparam("requirements", type_=JSONB)), {
        "id": requirement_id, "case_id": case_id, "requirements": values["requirements"], "reason": reason,
    })
    db.execute(text("UPDATE cases SET requirement_number=1 WHERE id=:id"), {"id": case_id})
    db.execute(text("""
        UPDATE purchase_setups SET case_id=:case, edits=:edits, version=version+1, updated_at=clock_timestamp()
        WHERE id=:id
    """).bindparams(bindparam("edits", type_=JSONB)), {"id": draft["id"], "case": case_id, "edits": values})
    record(db, event, actor_id=owner_id, case_id=case_id,
           resource_id=requirement_id, run_id=draft["active_run"], request_id=request_id)
    return case_id
