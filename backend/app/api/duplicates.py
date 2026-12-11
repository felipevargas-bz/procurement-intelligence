from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import text

from app.api.cases import REASON, case_row
from app.api.common import Idempotency, Operation, idempotent_response, json_response, require_version
from app.audit.events import record
from app.domain import duplicates
from app.domain.rules import Model

router = APIRouter(prefix="/v1/cases")
RequestUUID = Annotated[UUID, Field(strict=False)]


class Decision(Model):
    quote_revision_id: RequestUUID
    canonical_quote_revision_id: RequestUUID
    decision: Literal["CONFIRM", "REJECT"]
    reason: REASON


def quotes(operation, case_id, cursor: UUID | None = None):
    return [dict(item) for item in operation.db.execute(text("""
        SELECT q.id, q.current_revision, r.id AS revision_id, r.definition,
               r.confirmed_at, r.requirements_number, p.source_id, sr.content_hash, s.label AS source_label
        FROM quotes q JOIN quote_revisions r ON r.quote_id=q.id AND r.number=q.current_revision
        JOIN proposals p ON p.id=q.proposal_id AND p.case_id=q.case_id
        JOIN sources s ON s.id=p.source_id AND s.case_id=p.case_id
        JOIN source_revisions sr ON sr.source_id=p.source_id AND sr.number=p.source_revision
        WHERE q.case_id=:case AND (CAST(:cursor AS uuid) IS NULL OR q.id > :cursor)
        ORDER BY q.id LIMIT 101
    """), {"case": case_id, "cursor": cursor}).mappings()]


@router.get("/{case_id}/quotes")
def list_quotes(case_id: UUID, operation: Operation, cursor: UUID | None = None):
    case = case_row(operation, case_id)
    rows = quotes(operation, case_id, cursor)
    summaries = [
        {key: item[key] for key in ("id", "current_revision", "revision_id", "confirmed_at",
                                    "requirements_number", "source_id", "source_label")} |
        {"label": item["definition"].get("quotation_label", item["source_label"]),
         "label_style": item["definition"].get("label_style"),
         "source_declared_copy": bool(item["definition"].get("source_duplicate"))}
        for item in rows[:100]
    ]
    return json_response({
        "items": summaries, "next_cursor": rows[99]["id"] if len(rows) > 100 else None,
    }, version=case["version"])


@router.get("/{case_id}/duplicate-decisions")
def read_decisions(case_id: UUID, operation: Operation):
    case = case_row(operation, case_id)
    rows = quotes(operation, case_id)[:100]
    relations = duplicates.latest_decisions(operation.db, case_id)
    decided = {frozenset((item.quote_revision_id, item.canonical_quote_revision_id)) for item in relations}
    source_copies = {row["revision_id"] for row in rows if row["definition"].get("source_duplicate")}
    candidates = [
        item for item in duplicates.similarities(rows)
        if frozenset((item["quote_revision_id"], item["canonical_quote_revision_id"])) not in decided
        and item["quote_revision_id"] not in source_copies and item["canonical_quote_revision_id"] not in source_copies
    ]
    return json_response({
        "decisions": [dict(item) for item in relations[:100]], "candidates": candidates[:100],
    }, version=case["version"])


def current_revision(operation, case_id, revision_id):
    item = operation.db.execute(text("""
        SELECT q.id AS quote_id, q.current_revision, r.number, r.definition->'source_duplicate' IS NOT NULL AS source_declared_copy
        FROM quotes q JOIN quote_revisions r ON r.quote_id=q.id
        WHERE q.case_id=:case AND r.id=:revision
    """), {"case": case_id, "revision": revision_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Quotation revision not found")
    return item


@router.post("/{case_id}/duplicate-decisions", status_code=201)
def decide(case_id: UUID, payload: Decision, operation: Operation, request: Request):
    case = case_row(operation, case_id, for_update=True)
    source = current_revision(operation, case_id, payload.quote_revision_id)
    target = current_revision(operation, case_id, payload.canonical_quote_revision_id)
    if source.quote_id == target.quote_id:
        raise HTTPException(422, "Select two different quotations")
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    require_version(request, case["version"])
    if case["archived"] or source.current_revision != source.number or target.current_revision != target.number:
        raise HTTPException(412, "Use the current quotation revisions in an open case")
    if source.source_declared_copy or target.source_declared_copy:
        raise HTTPException(409, "Change the original source to correct a declared copy.")
    if payload.decision == "CONFIRM":
        try:
            duplicates.check_edge(duplicates.latest_decisions(operation.db, case_id),
                                  payload.quote_revision_id, payload.canonical_quote_revision_id)
        except ValueError as failure:
            raise HTTPException(409, str(failure)) from None
    decision_id = uuid4()
    operation.db.execute(text("""
        INSERT INTO duplicate_decisions (id,case_id,quote_id,quote_revision_id,canonical_id,canonical_quote_revision_id,
            decision,reason,actor_id)
        VALUES (:id,:case,:quote,:quote_revision_id,:canonical,:canonical_quote_revision_id,:decision,:reason,:owner)
    """), payload.model_dump() | {"id": decision_id, "case": case_id, "quote": source.quote_id,
                                 "canonical": target.quote_id, "owner": operation.owner_id})
    operation.db.execute(text("""
        UPDATE cases SET version=version+1, updated_at=now() WHERE id=:id
    """), {"id": case_id})
    record(operation.db, "DUPLICATE_DECIDED", actor_id=operation.owner_id, case_id=case_id, resource_id=decision_id,
           request_id=operation.request_id, metadata={"decision": payload.decision})
    return idempotent_response(replay, {"id": decision_id} | payload.model_dump(),
                               status=201, version=case["version"] + 1)
