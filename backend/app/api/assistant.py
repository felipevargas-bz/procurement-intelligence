from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import text

from app.api.cases import REASON, case_row
from app.api.common import Idempotency, Operation, idempotent_response
from app.api.review import active, proposal
from app.api.sources import accepted, register_source, scoped_source
from app.audit.events import record
from app.domain.rules import Model
from app.ingestion.sources import store_manual
from app.processing import jobs

router = APIRouter(prefix="/v1")


RequestUUID = Annotated[UUID, Field(strict=False)]


class AssistantRequest(Model):
    action: Literal["ORGANIZE", "REVISE", "ASK", "DRAFT_QUESTIONS", "PROPOSE_REQUIREMENTS"]
    message: REASON
    source_ids: Annotated[list[RequestUUID], Field(max_length=8)]
    proposal_id: RequestUUID | None = None
    analysis_id: RequestUUID | None = None
    language: Literal["en", "es"] = "en"


def queue_message(operation, request, case_id, action, message, source_ids, item, replay, analysis_id=None, language="en"):
    case = case_row(operation, case_id)
    if analysis_id is not None:
        from app.api.analyses import analysis
        selected = analysis(operation, analysis_id)
        if selected.case_id != case_id:
            raise HTTPException(404, "Analysis not found in this case")
        if action != "DRAFT_QUESTIONS" or selected.state != "SUCCEEDED":
            raise HTTPException(409, "Choose a completed analysis when drafting supplier questions")
    if case["archived"]:
        raise HTTPException(409, "Reopen the case to use the assistant")
    if item is not None and item.case_id != case_id:
        raise HTTPException(404, "Proposal not found in this case")
    references = []
    for identity in dict.fromkeys(source_ids):
        source = scoped_source(operation, identity, case_id=case_id)
        references.append({"id": str(source.id), "revision": source.current_revision})
    if item and str(item.source_id) not in {source["id"] for source in references}:
        references.append({"id": str(item.source_id), "revision": item.source_revision})
    if action in {"ORGANIZE", "PROPOSE_REQUIREMENTS"} and not references:
        registered = register_source(operation, case_id=case_id, kind="MANUAL_TEXT", label="Owner assistant request")
        store_manual(operation.db, source=registered, number=1, content=message.encode(), media="text/plain",
                     owner=operation.owner_id, reason="Owner provided assistant context")
        references.append({"id": str(registered), "revision": 1})

    source_id = UUID(references[0]["id"]) if references else None
    payload = {
        "action": action, "language": language, "analysis_id": str(analysis_id) if analysis_id else None, "sources": references, "requirements_number": case["requirement_number"],
        "proposal_id": str(item.id) if item else None, "proposal_revision": item.active_revision if item else None,
    }
    if references:
        payload["source_revision"] = references[0]["revision"]
    try:
        run_id = jobs.enqueue(operation.db, kind="ASSISTANT", case_id=case_id, source_id=source_id,
                              payload=payload, request_id=operation.request_id)
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None
    operation.db.execute(text("""
        INSERT INTO assistant_messages (id, case_id, run_id, role, body, proposal_id)
        VALUES (:id, :case, :run, 'OWNER', :body, :proposal)
    """), {"id": uuid4(), "case": case_id, "run": run_id, "body": message, "proposal": item.id if item else None})
    record(operation.db, "ASSISTANT_REQUESTED", actor_id=operation.owner_id, case_id=case_id,
           run_id=run_id, request_id=operation.request_id, metadata={"action": action})
    return idempotent_response(replay, accepted(source_id or case_id, run_id), status=202)


@router.post("/cases/{case_id}/assistant", status_code=202)
def ask(case_id: UUID, payload: AssistantRequest, operation: Operation, request: Request):
    case_row(operation, case_id)
    item = proposal(operation, payload.proposal_id, lock=True) if payload.proposal_id else None
    if item:
        if item.case_id != case_id:
            raise HTTPException(404, "Proposal not found in this case")
        active(item)
    if payload.action == "REVISE" and item is None:
        raise HTTPException(422, "Select a proposal to revise")
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json", exclude={"language"} if payload.language == "en" else None))
    if replay and (saved := replay.replay()):
        return saved
    return queue_message(operation, request, case_id, payload.action, payload.message, payload.source_ids, item, replay,
                         analysis_id=payload.analysis_id, language=payload.language)


@router.get("/cases/{case_id}/assistant")
def history(case_id: UUID, operation: Operation):
    case_row(operation, case_id)
    rows = operation.db.execute(text("""
        SELECT m.id, m.run_id, m.role, m.body, m.evidence, m.proposal_id, m.created_at, r.state
        FROM assistant_messages m JOIN runs r ON r.id=m.run_id AND r.case_id=m.case_id
        WHERE m.case_id=:id
        ORDER BY m.created_at DESC, m.id DESC LIMIT 20
    """), {"id": case_id}).mappings().all()
    return {"items": [dict(row) for row in reversed(rows)]}
