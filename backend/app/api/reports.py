from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.api.analyses import analysis
from app.api.cases import REASON
from app.api.cases import case_row, require_resolved_setup
from app.api.common import Idempotency, Operation, idempotent_response, json_response, require_version
from app.audit.events import record
from app.domain.comparison import recommendation_summary
from app.domain.report import MAX_EXPORT, draft_report, markdown, question_translations
from app.domain.rules import Identifier, Model
from app.processing.jobs import fingerprint

router = APIRouter(prefix="/v1")


class DraftQuestion(Model):
    quote_revision_id: Identifier
    index: Annotated[int, Field(ge=0, le=8192)]
    text: REASON


class ReportEdits(Model):
    questions: Annotated[list[DraftQuestion], Field(min_length=1, max_length=512)]


class Finalize(Model):
    acknowledged_findings: Annotated[list[Identifier], Field(max_length=8192)]
    owner_note: REASON | None = None


def report_at(operation, identifier, *, lock=False):
    suffix = "FOR UPDATE OF p" if lock else ""
    row = operation.db.execute(text(f"""
        SELECT p.id,p.case_id,p.analysis_id,p.current_revision AS revision,c.archived,
               d.status,d.content,d.content_hash,d.created_at,d.actor_id
        FROM reports p JOIN cases c ON c.id=p.case_id AND c.owner_id=:owner
        JOIN report_revisions d ON d.report_id=p.id AND d.number=p.current_revision
        WHERE p.id=:id {suffix}
    """), {"id": identifier, "owner": operation.owner_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Report not found")
    return dict(row)


def present(snapshot):
    content = snapshot["content"]
    return snapshot | {"question_translations": question_translations(snapshot),
                       "recommendation": recommendation_summary(content["result"], content["inputs"])}


def save_snapshot(operation, identifier, number, status, content):
    operation.db.execute(text("""
        INSERT INTO report_revisions (report_id,number,status,content,content_hash,actor_id)
        VALUES (:id,:number,:status,:content,:hash,:owner)
    """).bindparams(bindparam("content", type_=JSONB)), {
        "id": identifier, "number": number, "status": status, "content": content,
        "hash": fingerprint(content), "owner": operation.owner_id,
    })


@router.get("/analyses/{identity}/reports")
def report_for_analysis(identity: UUID, operation: Operation):
    analysis(operation, identity)
    identifier = operation.db.execute(text("SELECT id FROM reports WHERE analysis_id=:id"),
                                      {"id": identity}).scalar()
    return present(report_at(operation, identifier)) if identifier else None


@router.post("/analyses/{identity}/reports", status_code=201)
def create_report(identity: UUID, operation: Operation, request: Request):
    selected = analysis(operation, identity)
    replay = Idempotency.from_request(operation, request, {})
    if replay and (saved := replay.replay()):
        return saved
    if selected.state != "SUCCEEDED" or selected.result is None:
        raise HTTPException(409, "The deterministic analysis is not ready")
    current = operation.db.execute(text("SELECT id FROM reports WHERE analysis_id=:id"),
                                   {"id": identity}).scalar()
    if current:
        report = report_at(operation, current)
        return idempotent_response(replay, present(report), status=200, version=report["revision"])
    if selected.archived:
        raise HTTPException(409, "Reopen the case to create a report")
    identifier = uuid4()
    content = draft_report(selected)
    operation.db.execute(text("""
        INSERT INTO reports (id,case_id,analysis_id,current_revision) VALUES (:id,:case,:analysis,1)
    """), {"id": identifier, "case": selected.case_id, "analysis": identity})
    save_snapshot(operation, identifier, 1, "DRAFT", content)
    record(operation.db, "REPORT_DRAFTED", actor_id=operation.owner_id, case_id=selected.case_id,
           resource_id=identifier, run_id=selected.run_id, request_id=operation.request_id)
    return idempotent_response(replay, present(report_at(operation, identifier)), status=201, version=1)


@router.get("/reports/{identifier}")
def report_detail(identifier: UUID, operation: Operation):
    data = report_at(operation, identifier)
    return json_response(present(data), version=data["revision"])


@router.patch("/reports/{identifier}")
def edit_report(identifier: UUID, payload: ReportEdits, operation: Operation, request: Request):
    current = report_at(operation, identifier, lock=True)
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    require_version(request, current["revision"])
    if current["status"] != "DRAFT" or current["archived"]:
        raise HTTPException(409, "Open a draft report to edit supplier questions")
    drafts = {item["quote_revision_id"]: item["questions"] for item in current["content"]["supplier_question_drafts"]}
    seen = set()
    for entry in payload.questions:
        key = (entry.quote_revision_id, entry.index)
        questions = drafts.get(entry.quote_revision_id, [])
        if key in seen or entry.index >= len(questions):
            raise HTTPException(422, "A question does not belong to this report")
        seen.add(key)
        questions[entry.index].update(text=entry.text, owner_edited=True)
    number = current["revision"] + 1
    save_snapshot(operation, identifier, number, "DRAFT", current["content"])
    operation.db.execute(text("UPDATE reports SET current_revision=:number WHERE id=:id"),
                         {"id": identifier, "number": number})
    record(operation.db, "REPORT_QUESTIONS_EDITED", actor_id=operation.owner_id, case_id=current["case_id"],
           resource_id=identifier, request_id=operation.request_id, metadata={"revision": number})
    return idempotent_response(replay, present(report_at(operation, identifier)), status=200, version=number)


@router.post("/reports/{identifier}/finalize")
def finalize(identifier: UUID, payload: Finalize, operation: Operation, request: Request):
    current = report_at(operation, identifier, lock=True)
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    require_version(request, current["revision"])
    if current["status"] != "DRAFT" or current["archived"]:
        raise HTTPException(409, "This report cannot be finalized")
    require_resolved_setup(operation, case_row(operation, current["case_id"]))
    needed = {item["id"] for item in current["content"]["issues"] if item["acknowledge"]}
    if needed != set(payload.acknowledged_findings):
        raise HTTPException(422, "Acknowledge the remaining findings before finalizing")
    content = current["content"] | {
        "acknowledged_findings": sorted(needed), "owner_note": payload.owner_note,
    }
    number = current["revision"] + 1
    save_snapshot(operation, identifier, number, "FINALIZED", content)
    operation.db.execute(text("UPDATE reports SET current_revision=:number WHERE id=:id"),
                         {"id": identifier, "number": number})
    record(operation.db, "REPORT_FINALIZED", actor_id=operation.owner_id, case_id=current["case_id"],
           resource_id=identifier, request_id=operation.request_id, metadata={"revision": 2})
    return idempotent_response(replay, present(report_at(operation, identifier)), status=200, version=number)


@router.get("/reports/{identifier}/export")
def export(identifier: UUID, operation: Operation, format: Literal["json", "markdown"] = "json",
           lang: Literal["en", "es"] = "en"):
    snapshot = report_at(operation, identifier)
    if snapshot["status"] != "FINALIZED":
        raise HTTPException(409, "Finalize the report before downloading")
    material = {key: value for key, value in snapshot.items() if key != "archived"}
    if format == "json":
        content = snapshot["content"]
        if "recommendation" not in content["result"]:
            material["recommendation"] = recommendation_summary(content["result"], content["inputs"])
        data = json_response(material).body
        media_type, suffix = "application/json", "json"
    else:
        data = markdown(snapshot, lang).encode()
        media_type, suffix = "text/markdown", "md"
    if len(data) > MAX_EXPORT:
        raise HTTPException(413, "The report exceeds the download limit")
    return Response(data, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="report-{identifier}-{snapshot["revision"]}.{suffix}"',
        "Cache-Control": "no-store",
    })
