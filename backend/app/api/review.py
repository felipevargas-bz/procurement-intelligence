from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.api.cases import REASON, case_row
from app.api.common import Idempotency, Operation, idempotent_response, json_response, require_version
from app.api.sources import ingestion_issues
from app.audit.events import record
from app.domain.duplicates import inherited_facts, latest_decisions
from app.domain.review import acknowledgement, manual_changes, referenced_evidence, verify_evidence
from app.domain.rules import Identifier, Key, Model, RuleSet, Scalar, price_field, typed_value
from app.ingestion.sources import append_revision, fields_for
from app.processing import jobs

router = APIRouter(prefix="/v1")


class Changes(Model):
    changes: Annotated[dict[Key, Scalar | None], Field(min_length=1, max_length=64)]
    reason: REASON


class Manual(Changes):
    mode: Literal["MANUAL"]


class Assisted(Model):
    language: Literal["en", "es"] = "en"
    mode: Literal["ASSISTED"]
    instruction: REASON


class Confirmation(Model):
    reviewed_evidence_ids: Annotated[list[Identifier], Field(max_length=2048)]
    acknowledged_findings: Annotated[list[str], Field(max_length=128)]
    reason: REASON | None = None
    changes: Annotated[dict[Key, Scalar | None], Field(min_length=1, max_length=64)] | None = None


class Reject(Model):
    reason: REASON


def proposal(operation: Operation, proposal_id: UUID, *, lock: bool = False):
    suffix = "FOR UPDATE OF p" if lock else ""
    item = operation.db.execute(text(f"""
        SELECT p.*, s.current_revision AS source_active,
               (p.requirements_number IS NOT DISTINCT FROM c.requirement_number OR
                (previous.definition->'fields' = current.definition->'fields' AND
                 previous.definition->'rules' = current.definition->'rules')) IS TRUE AS requirements_match,
               c.archived, d.definition, d.reason, d.actor_id, d.created_at,
               COALESCE(d.review_run_id, p.run_id) AS current_run,
               CASE
                 WHEN p.kind='QUOTATION' AND EXISTS (
                   SELECT 1 FROM quote_revisions qr WHERE qr.proposal_id=p.id AND qr.proposal_revision=p.active_revision
                 ) THEN 'SUCCEEDED'
                 WHEN p.kind='QUOTATION' AND r.state='SUCCEEDED' THEN 'WAITING_REVIEW'
                 ELSE r.state
               END AS run_state
        FROM proposals p JOIN cases c ON c.id=p.case_id AND c.owner_id=:owner
        LEFT JOIN requirement_revisions previous ON previous.case_id=c.id AND previous.number=p.requirements_number
        LEFT JOIN requirement_revisions current ON current.case_id=c.id AND current.number=c.requirement_number
        JOIN sources s ON s.id=p.source_id AND s.case_id=p.case_id
        JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=p.active_revision
        JOIN runs r ON r.id=COALESCE(d.review_run_id,p.run_id) AND r.case_id=p.case_id
        WHERE p.id=:id {suffix}
    """), {"id": proposal_id, "owner": operation.owner_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Proposal not found")
    return item


@router.get("/cases/{case_id}/quotation-reviews")
def review_queue(case_id: UUID, operation: Operation, cursor: UUID | None = None):
    case = case_row(operation, case_id)
    schema = fields_for(operation.db, case_id, case["requirement_number"])
    price = price_field(schema)
    exclusions = {item.quote_revision_id for item in latest_decisions(operation.db, case_id)
                  if item.decision == "CONFIRM"}
    rows = operation.db.execute(text("""
        WITH offers AS (
            SELECT p.id, p.source_id, p.source_revision, s.created_at, p.ordinal,
                   COALESCE(d.definition->>'quotation_label', s.label) AS label,
                   d.definition->>'label_style' AS label_style, q.id AS quote_revision_id,
                   p.active_revision AS revision,
                   (SELECT jsonb_agg(jsonb_build_object('field', fact->'field', 'status', fact->'status',
                             'value', fact->'value', 'missing_kind', fact->'missing_kind'))
                    FROM jsonb_array_elements(d.definition->'facts') AS fact) AS facts,
                   d.definition->'additional_details' AS additional_details,
                   d.definition->'source_duplicate'->>'target_label' AS duplicate_of,
                   d.definition->'source_duplicate'->>'canonical_proposal_id' AS duplicate_target_id,
                   COALESCE(jsonb_array_length(d.definition->'findings'),0) > 0 AS has_findings,
                   q.id IS NULL AND s.kind = 'FILE'
                       AND COALESCE(d.definition->>'extraction_status' IN ('FAILED','UNAVAILABLE'),false)
                       AS needs_manual_entry,
                   CASE WHEN p.source_revision <> s.current_revision OR
                             (p.requirements_number IS DISTINCT FROM :requirements AND
                              (previous.definition->'fields' = current.definition->'fields' AND
                               previous.definition->'rules' = current.definition->'rules') IS NOT TRUE) THEN 'stale'
                        WHEN q.id IS NOT NULL THEN 'reviewed'
                        WHEN r.state IN ('WAITING_REVIEW', 'SUCCEEDED') AND p.requirements_number IS NOT NULL THEN 'pending'
                        ELSE 'unavailable' END AS status,
                   (SELECT fact->'value'->>'currency'
                    FROM jsonb_array_elements(q.definition->'facts') AS fact
                    WHERE fact->>'field'=:price AND fact->>'status'='KNOWN' LIMIT 1) AS price_currency
            FROM proposals p
            LEFT JOIN requirement_revisions previous ON previous.case_id=p.case_id AND previous.number=p.requirements_number
            LEFT JOIN requirement_revisions current ON current.case_id=p.case_id AND current.number=:requirements
            JOIN sources s ON s.id=p.source_id AND s.case_id=p.case_id
            JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=p.active_revision
            JOIN runs r ON r.id=COALESCE(d.review_run_id,p.run_id) AND r.case_id=p.case_id
            LEFT JOIN quote_revisions q ON q.proposal_id=p.id AND q.proposal_revision=p.active_revision
            WHERE p.case_id=:case AND p.kind='QUOTATION' AND p.rejected_at IS NULL
              AND NOT (p.active_revision=1 AND q.id IS NULL AND d.actor_id IS NULL
                  AND s.kind='MANUAL_TEXT'
                  AND COALESCE(d.definition->>'extraction_status' IN ('FAILED','UNAVAILABLE'),false))
        )
        SELECT id, source_id, source_revision, label, label_style, quote_revision_id, status, price_currency,
               needs_manual_entry, revision, facts, additional_details, duplicate_of, duplicate_target_id, has_findings
        FROM offers
        WHERE CAST(:cursor AS uuid) IS NULL OR (created_at,ordinal,id) >
            (SELECT created_at,ordinal,id FROM offers WHERE id=:cursor)
        ORDER BY created_at,ordinal,id LIMIT 101
    """), {"case": case_id, "requirements": case["requirement_number"], "cursor": cursor, "price": price}).mappings().all()
    return {"items": [dict(item) | {"status": "duplicate" if item.quote_revision_id in exclusions else item.status}
                      for item in rows[:100]], "next_cursor": rows[99].id if len(rows) > 100 else None,
            "ingestion_issues": ingestion_issues(operation.db, case_id) if cursor is None else []}



def active(item):
    if item.archived or item.source_revision != item.source_active or not item.requirements_match:
        raise HTTPException(412, "The case or source has changed. Review a draft from the current revisions.")
    if item.rejected_at is not None:
        raise HTTPException(409, "This proposal was rejected")
    if item.run_state not in {"WAITING_REVIEW", "SUCCEEDED"}:
        raise HTTPException(409, "This proposal is not ready for review")


def surface(item, operation):
    return {
        "id": item.id, "case_id": item.case_id, "source_id": item.source_id, "source_revision": item.source_revision,
        "requirements_number": item.requirements_number, "revision": item.active_revision,
        "run_id": item.current_run, "run_state": item.run_state, "kind": item.kind,
        "stale": item.source_revision != item.source_active or not item.requirements_match,
        "archived": item.archived, "rejected": item.rejected_at is not None, "reason": item.reason,
        "definition": item.definition,
        "fields": [field.model_dump(mode="json", exclude_none=True)
                   for field in fields_for(operation.db, item.case_id, item.requirements_number).values()],
        "acknowledgements": [acknowledgement(entry) for entry in item.definition.get("findings", [])],
    }


@router.get("/proposals/{proposal_id}")
def details(proposal_id: UUID, operation: Operation):
    item = proposal(operation, proposal_id)
    return json_response(surface(item, operation), version=item.active_revision)


@router.post("/proposals/{proposal_id}/revisions", status_code=201)
def revise(
    proposal_id: UUID, payload: Annotated[Manual | Assisted, Field(discriminator="mode")],
    operation: Operation, request: Request,
):
    item = proposal(operation, proposal_id, lock=True)
    values = payload.model_dump(mode="json", exclude={"language"} if isinstance(payload, Assisted) and payload.language == "en" else None)
    replay = Idempotency.from_request(operation, request, values)
    if replay and (saved := replay.replay()):
        return saved
    active(item)
    require_version(request, item.active_revision)
    if isinstance(payload, Assisted):
        from app.api.assistant import queue_message
        return queue_message(operation, request, item.case_id, "REVISE", payload.instruction,
                             [item.source_id], item, replay, language=payload.language)
    return owner_edit(operation, item, payload, replay)


def owner_edit(operation, item, payload, replay):
    if item.kind != "QUOTATION":
        raise HTTPException(409, "Edit requirement fields through the case workspace")
    schema = fields_for(operation.db, item.case_id, item.requirements_number)
    try:
        definition = manual_changes(item.definition, schema, payload.model_dump(mode="json")["changes"],
                                    operation.owner_id, payload.reason)
    except ValueError:
        raise HTTPException(422, "The changes do not match the case field definitions") from None
    run_id = item.current_run
    if item.run_state == "SUCCEEDED":
        run_id = jobs.enqueue(operation.db, case_id=item.case_id, source_id=item.source_id, kind="OWNER_REVIEW",
                              waiting_review=True, result_ref=item.id, request_id=operation.request_id,
                              payload={"source_revision": item.source_revision})
    version = append_revision(operation.db, item, definition, payload.reason, operation.owner_id, run_id)
    record(operation.db, "PROPOSAL_REVISED", actor_id=operation.owner_id, case_id=item.case_id,
           resource_id=item.id, run_id=run_id, request_id=operation.request_id, metadata={"revision": version})
    return idempotent_response(replay, surface(proposal(operation, item.id), operation), status=201, version=version)


@router.post("/proposals/{proposal_id}/reject")
def reject(proposal_id: UUID, payload: Reject, operation: Operation, request: Request):
    item = proposal(operation, proposal_id, lock=True)
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    active(item)
    require_version(request, item.active_revision)
    if item.run_state != "WAITING_REVIEW":
        raise HTTPException(409, "A confirmed proposal cannot be rejected")
    operation.db.execute(text("""
        UPDATE proposals SET rejected_at = clock_timestamp(), rejected_reason = :reason WHERE id = :id
    """), {"id": proposal_id, "reason": payload.reason})
    record(operation.db, "PROPOSAL_REJECTED", actor_id=operation.owner_id, case_id=item.case_id,
           resource_id=item.id, run_id=item.current_run, request_id=operation.request_id)
    return idempotent_response(replay, surface(proposal(operation, item.id), operation), status=200, version=item.active_revision)


@router.post("/proposals/{proposal_id}/confirm", status_code=201)
def confirm(proposal_id: UUID, payload: Confirmation, operation: Operation, request: Request):
    item = proposal(operation, proposal_id, lock=True)
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    active(item)
    require_version(request, item.active_revision)
    db = operation.db
    if item.kind == "REQUIREMENTS":
        return confirm_requirements(operation, item, payload, replay)
    if not item.requirements_number:
        raise HTTPException(409, "A published case field schema is required")
    existing = db.execute(text("""
        SELECT id FROM quote_revisions WHERE proposal_id=:id AND proposal_revision=:number
    """), {"id": item.id, "number": item.active_revision}).scalar()
    if (existing is not None and not payload.changes) or (existing is None and item.run_state != "WAITING_REVIEW"):
        raise HTTPException(409, "This version is already confirmed")
    duplicate = item.definition.get("source_duplicate")
    if duplicate and payload.changes:
        raise HTTPException(422, "Correct the original quotation for this source-declared copy.")
    if payload.changes:
        if not payload.reason:
            raise HTTPException(422, "Add one note explaining the corrections")
        schema = fields_for(db, item.case_id, item.requirements_number)
        try:
            corrected = manual_changes(item.definition, schema, payload.model_dump(mode="json")["changes"],
                                       operation.owner_id, payload.reason)
        except ValueError:
            raise HTTPException(422, "One or more corrections are invalid. No changes were saved.") from None
        revision = append_revision(db, item, corrected, payload.reason, operation.owner_id, item.current_run)
        record(db, "PROPOSAL_REVISED", actor_id=operation.owner_id, case_id=item.case_id,
               resource_id=item.id, run_id=item.current_run, request_id=operation.request_id,
               metadata={"revision": revision})
        item = proposal(operation, item.id)
    needed = referenced_evidence(item.definition["facts"])
    evidence = {entry["id"]: entry for entry in item.definition.get("evidence", [])}
    if not needed <= set(payload.reviewed_evidence_ids) or set(payload.reviewed_evidence_ids) - evidence.keys():
        raise HTTPException(422, "Review the evidence used by this proposal")
    if any(key not in evidence or not verify_evidence(db, item.case_id, evidence[key]) for key in needed):
        raise HTTPException(422, "A source reference could not be verified")
    definition = item.definition
    if duplicate:
        declaration = duplicate["evidence"]
        if declaration["id"] not in payload.reviewed_evidence_ids or not verify_evidence(db, item.case_id, declaration):
            raise HTTPException(422, "Review the copy declaration in the original text.")
        canonical = db.execute(text("""
            SELECT q.id, r.id AS revision_id, r.definition
            FROM quotes q JOIN quote_revisions r ON r.quote_id=q.id AND r.number=q.current_revision
            JOIN proposals p ON p.id=q.proposal_id AND p.case_id=q.case_id
            WHERE q.case_id=:case AND p.id=:target AND p.source_id=:source AND p.source_revision=:revision
                AND r.requirements_number=:requirements AND p.rejected_at IS NULL
            FOR SHARE OF q
        """), {"case": item.case_id, "target": duplicate["canonical_proposal_id"], "source": item.source_id,
               "revision": item.source_revision, "requirements": item.requirements_number}).mappings().first()
        if canonical is None or canonical["definition"].get("source_duplicate"):
            raise HTTPException(409, "Review the original quotation before confirming its copy.")
        definition = definition | inherited_facts(canonical["definition"], declaration) | {
            "source_duplicate": duplicate | {"canonical_quote_id": str(canonical.id),
                                             "canonical_quote_revision_id": str(canonical.revision_id)},
        }
    findings = {acknowledgement(entry) for entry in item.definition.get("findings", [])}
    if not findings <= set(payload.acknowledged_findings):
        raise HTTPException(422, "Acknowledge all unresolved findings")
    schema = fields_for(db, item.case_id, item.requirements_number)
    for fact in item.definition["facts"]:
        if fact["field"] not in schema:
            raise HTTPException(422, "A proposed fact is outside the case schema")
        if fact["status"] == "KNOWN":
            try:
                typed_value(schema[fact["field"]], fact["value"])
            except ValueError:
                raise HTTPException(422, "A proposed fact has an invalid value") from None
            if not fact["evidence_refs"] and not fact.get("owner_assertion"):
                raise HTTPException(422, "A known fact has no verified evidence")
    quote = db.execute(text("SELECT id, current_revision FROM quotes WHERE proposal_id=:id FOR UPDATE"),
                       {"id": item.id}).mappings().first()
    quote_id, revision = (quote.id, quote.current_revision + 1) if quote else (uuid4(), 1)
    if quote is None:
        db.execute(text("INSERT INTO quotes (id, case_id, proposal_id, current_revision) VALUES (:id,:case,:proposal,1)"),
                   {"id": quote_id, "case": item.case_id, "proposal": item.id})
    else:
        db.execute(text("UPDATE quotes SET current_revision=:number WHERE id=:id"), {"number": revision, "id": quote_id})
    record_id = uuid4()
    db.execute(text("""
        INSERT INTO quote_revisions (id, quote_id, number, proposal_id, proposal_revision, requirements_number,
            definition, reason, confirmed_by)
        VALUES (:id, :quote, :number, :proposal, :proposal_revision, :requirements, :definition, :reason, :owner)
    """).bindparams(bindparam("definition", type_=JSONB)), {
        "id": record_id, "quote": quote_id, "number": revision, "proposal": item.id,
        "proposal_revision": item.active_revision, "requirements": item.requirements_number,
        "definition": definition | {"acknowledged_findings": sorted(findings)},
        "reason": payload.reason, "owner": operation.owner_id,
    })
    if duplicate:
        decision = uuid4()
        db.execute(text("""
            INSERT INTO duplicate_decisions (id,case_id,quote_id,quote_revision_id,canonical_id,canonical_quote_revision_id,
                decision,reason,actor_id)
            VALUES (:id,:case,:quote,:revision,:canonical,:basis,'CONFIRM',:reason,:owner)
        """), {"id": decision, "case": item.case_id, "quote": quote_id, "revision": record_id,
               "canonical": canonical.id, "basis": canonical.revision_id, "reason": "The source explicitly declares this copy.",
               "owner": operation.owner_id})
        record(db, "DUPLICATE_DECIDED", actor_id=operation.owner_id, case_id=item.case_id, resource_id=decision,
               run_id=item.current_run, request_id=operation.request_id, metadata={"decision": "CONFIRM"})
    seal_review(operation, item, record_id)
    record(db, "QUOTATION_CONFIRMED", actor_id=operation.owner_id, case_id=item.case_id, resource_id=record_id,
           request_id=operation.request_id, run_id=item.current_run, metadata={"revision": revision})
    return idempotent_response(replay, {"id": quote_id, "revision_id": record_id, "revision": revision},
                               status=201, version=revision)


def seal_review(operation, item, result_id):
    row = operation.db.execute(text("""
        UPDATE runs SET state='SUCCEEDED', result_ref=:ref WHERE id=:id AND case_id=:case AND (state='WAITING_REVIEW' OR (:quote AND state='SUCCEEDED'))
    """), {"ref": result_id, "id": item.current_run, "case": item.case_id, "quote": item.kind == "QUOTATION"})
    if row.rowcount != 1:
        raise HTTPException(409, "The review is no longer active")
    jobs.event(operation.db, item.current_run, "OWNER_CONFIRMED")


def confirm_requirements(operation, item, payload, replay):
    if item.run_state != "WAITING_REVIEW":
        raise HTTPException(409, "This version is already confirmed")
    if not payload.reason:
        raise HTTPException(422, "Enter a reason for publishing requirements")
    case = case_row(operation, item.case_id, for_update=True)
    definition = RuleSet.model_validate(item.definition["requirements"]).model_dump(mode="json", exclude_none=True)
    number = (case["requirement_number"] or 0) + 1
    revision_id = uuid4()
    operation.db.execute(text("""
        INSERT INTO requirement_revisions (id, case_id, number, definition, reason)
        VALUES (:id, :case, :number, :definition, :reason)
    """).bindparams(bindparam("definition", type_=JSONB)), {
        "id": revision_id, "case": item.case_id, "number": number, "definition": definition, "reason": payload.reason,
    })
    operation.db.execute(text("""
        UPDATE cases SET requirement_number=:revision, version=version+1, updated_at=now() WHERE id=:id
    """), {"id": item.case_id, "revision": number})
    seal_review(operation, item, revision_id)
    record(operation.db, "REQUIREMENTS_CONFIRMED", actor_id=operation.owner_id, case_id=item.case_id,
           resource_id=revision_id, run_id=item.current_run, request_id=operation.request_id)
    return idempotent_response(replay, {"id": revision_id, "number": number}, status=201, version=number)


def quote_at(operation, quote_id: UUID, *, lock=False):
    suffix = "FOR UPDATE OF q" if lock else ""
    item = operation.db.execute(text(f"""
        SELECT q.id, q.case_id, q.proposal_id, q.current_revision, r.id AS revision_id,
               r.definition, r.confirmed_at
        FROM quotes q JOIN cases c ON c.id=q.case_id AND c.owner_id=:owner
        JOIN quote_revisions r ON r.quote_id=q.id AND r.number=q.current_revision
        WHERE q.id=:id {suffix}
    """), {"id": quote_id, "owner": operation.owner_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Quotation not found")
    return item


@router.get("/quotes/{quote_id}")
def quote_detail(quote_id: UUID, operation: Operation):
    item = quote_at(operation, quote_id)
    rows = operation.db.execute(text("""
        SELECT id, number, confirmed_at, reason FROM quote_revisions WHERE quote_id=:id ORDER BY number DESC LIMIT 100
    """), {"id": quote_id}).mappings().all()
    return json_response(dict(item) | {"revisions": [dict(row) for row in rows]}, version=item.current_revision)


@router.post("/quotes/{quote_id}/revisions", status_code=201)
def edit_quote(quote_id: UUID, payload: Changes, operation: Operation, request: Request):
    quote = quote_at(operation, quote_id, lock=True)
    proposal_item = proposal(operation, quote.proposal_id, lock=True)
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    require_version(request, quote.current_revision)
    active(proposal_item)
    if proposal_item.run_state != "SUCCEEDED":
        raise HTTPException(409, "Review the pending quotation draft first")
    return owner_edit(operation, proposal_item, payload, replay)
