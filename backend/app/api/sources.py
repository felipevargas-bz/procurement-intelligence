from datetime import datetime
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from hashlib import sha256

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field, StringConstraints
from sqlalchemy import text

from app.api.cases import REASON, TITLE, case_row
from app.api.common import Idempotency, Operation, idempotent_response, require_version
from app.audit.events import record
from app.domain.fx import rate_decimal
from app.domain.rules import Key, Model, Scalar
from app.ingestion import sources
from app.ingestion.source_names import source_title
from app.processing import jobs, spool
from app.processing.worker import StageFailure

router = APIRouter()
Pasted = Annotated[str, StringConstraints(min_length=1, max_length=sources.MAX_TEXT_BYTES, pattern=r"^[^\x00]*$")]
Note = Annotated[str, StringConstraints(max_length=4000, pattern=r"^[^\x00]*$")]


class NewText(Model):
    input_kind: Literal["MANUAL_TEXT"]
    label: TITLE | None = None
    text: Pasted
    language: Literal["en", "es"] | None = None


class Form(Model):
    fields: Annotated[dict[Key, Scalar | None], Field(max_length=64)]
    note: Note = ""
    request_assistance: bool = False


class NewForm(Form):
    label: TITLE | None = None


class EditText(Model):
    input_kind: Literal["MANUAL_TEXT"]
    text: Pasted
    language: Literal["en", "es"] | None = None
    reason: REASON


class EditForm(Form):
    input_kind: Literal["FORM"]
    reason: REASON


Edit = Annotated[EditText | EditForm, Field(discriminator="input_kind")]


class Accepted(Model):
    run_id: UUID
    state: Literal["QUEUED"]
    resource_id: UUID
    status_url: str


class Captured(Model):
    source_id: UUID
    source_revision: int
    run_id: UUID
    proposal_id: UUID
    state: Literal["WAITING_REVIEW"]


class SourceSummary(Model):
    id: UUID
    case_id: UUID
    kind: Literal["FORM", "MANUAL_TEXT", "FILE"]
    label: str
    current_revision: int
    created_at: datetime
    scan_state: str


def scoped_source(operation: Operation, source_id: UUID, *, case_id: UUID | None = None, for_update: bool = False):
    lock = "FOR UPDATE OF s" if for_update else ""
    row = operation.db.execute(text(f"""
        SELECT s.id, s.case_id, s.kind, s.label, s.current_revision, s.created_at
        FROM sources s JOIN cases c ON c.id = s.case_id AND c.owner_id = :owner_id
        WHERE s.id = :id AND (CAST(:case_id AS uuid) IS NULL OR s.case_id = :case_id) {lock}
    """), {"id": source_id, "owner_id": operation.owner_id, "case_id": case_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Source not found")
    return row


def accepted(source_id: UUID, run_id: UUID):
    return {"run_id": run_id, "state": "QUEUED", "resource_id": source_id, "status_url": f"/api/runs/{run_id}"}


def register_source(operation: Operation, *, case_id: UUID, kind: str, label: str) -> UUID:
    source_id = uuid4()
    operation.db.execute(text("""
        INSERT INTO sources (id, case_id, kind, label, current_revision, created_by)
        VALUES (:id, :case_id, :kind, :label, 1, :owner)
    """), {"id": source_id, "case_id": case_id, "kind": kind, "label": label, "owner": operation.owner_id})
    return source_id


def capture(
    operation: Operation, request: Request, case_id: UUID,
    payload: NewText | NewForm | EditText | EditForm, existing: UUID | None = None,
):
    case = case_row(operation, case_id)
    previous = scoped_source(operation, existing, case_id=case_id, for_update=True) if existing else None
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json", exclude_unset=True))
    if replay and (saved := replay.replay()):
        return saved
    if case["archived"]:
        raise HTTPException(409, "Reopen the case to add sources")
    kind = "FORM" if isinstance(payload, Form) else "MANUAL_TEXT"
    if previous is not None:
        if previous.kind != kind:
            raise HTTPException(409, "A source revision must preserve the input kind")
        require_version(request, previous.current_revision)
    schema = sources.fields_for(operation.db, case_id, case["requirement_number"])
    form = isinstance(payload, Form)
    if form:
        values = payload.model_dump(mode="json")["fields"]
        try:
            sources.validate_form(schema, values)
        except ValueError:
            raise HTTPException(422, "Structured fields do not match the case schema") from None
        content = sources.encode_form(values, payload.note)
        if len(content) > sources.MAX_FORM_BYTES:
            raise HTTPException(413, "Structured form exceeds the size limit")
    else:
        values = {}
        content = payload.text.encode("utf-8")
        if not payload.text.strip():
            raise HTTPException(422, "Enter source text")
        if len(content) > sources.MAX_TEXT_BYTES:
            raise HTTPException(413, "Pasted text exceeds the size limit")
    if previous:
        source_id = previous.id
    else:
        label = payload.label or (source_title(payload.text) if isinstance(payload, NewText) else None)
        label = label or ("Pasted text" if isinstance(payload, NewText) else "Untitled quotation")
        source_id = register_source(operation, case_id=case_id, kind=kind, label=label)
    revision = previous.current_revision + 1 if previous else 1
    reason = payload.reason if previous else "Initial owner capture"
    sources.store_manual(
        operation.db, source=source_id, number=revision, content=content,
        media="application/json" if form else "text/plain",
        owner=operation.owner_id, reason=reason,
    )
    if previous:
        operation.db.execute(text("UPDATE sources SET current_revision = :revision WHERE id = :id"),
                             {"revision": revision, "id": source_id})

    immediate = form and not payload.request_assistance
    proposal_id = uuid4() if immediate else None
    try:
        run_id = jobs.enqueue(
            operation.db, kind="MANUAL_CAPTURE", case_id=case_id, source_id=source_id,
            payload={"source_revision": revision, "requirements_number": case["requirement_number"],
                     "derive_label": isinstance(payload, NewText) and not payload.label
                     or isinstance(payload, EditText) and previous.label in {"Pasted text", "Untitled quotation"},
                     **({"paste_batch": True, "language": payload.language} if not form else {}),
                     **({"system_label": "Untitled quotation"} if isinstance(payload, NewForm) and not payload.label else {})},
            request_id=operation.request_id, waiting_review=immediate, result_ref=proposal_id,
        )
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None

    if immediate:
        sources.save_draft(
            operation.db, proposal_id=proposal_id, run_id=run_id, case_id=case_id, source_id=source_id,
            source_revision=revision, requirements_number=case["requirement_number"],
            definition={"facts": sources.draft_facts(schema, values, operation.owner_id),
                        "quotation_label": label if not previous else previous.label,
                        **({"label_style": "untitled"} if isinstance(payload, NewForm) and not payload.label else {}),
                        "evidence": [], "findings": [], "coverage_complete": True},
            actor_id=operation.owner_id, reason=reason,
        )
    record(operation.db, "SOURCE_REVISED" if previous else "SOURCE_RECEIVED", actor_id=operation.owner_id,
           case_id=case_id, resource_id=source_id, run_id=run_id, request_id=operation.request_id,
           metadata={"kind": kind, "revision": revision})
    if immediate:
        data = {"source_id": source_id, "source_revision": revision, "run_id": run_id,
                "proposal_id": proposal_id, "state": "WAITING_REVIEW"}
        return idempotent_response(replay, data, status=201, version=revision)
    return idempotent_response(replay, accepted(source_id, run_id), status=202, version=revision)


@router.post("/v1/cases/{case_id}/sources/text", status_code=202, response_model=Accepted)
def pasted(case_id: UUID, payload: NewText, request: Request, operation: Operation):
    return capture(operation, request, case_id, payload)


@router.post("/v1/cases/{case_id}/sources/form", status_code=201, response_model=Captured | Accepted)
def structured(case_id: UUID, payload: NewForm, request: Request, operation: Operation):
    return capture(operation, request, case_id, payload)


@router.post("/v1/cases/{case_id}/sources/{source_id}/revisions", status_code=201, response_model=Captured | Accepted)
def revise(case_id: UUID, source_id: UUID, payload: Edit, request: Request, operation: Operation):
    return capture(operation, request, case_id, payload, existing=source_id)


@router.get("/v1/cases/{case_id}/sources")
def source_list(case_id: UUID, operation: Operation, cursor: UUID | None = None):
    case_row(operation, case_id)
    rows = operation.db.execute(text("""
        SELECT s.id, s.case_id, s.kind, s.label, s.current_revision, s.created_at, r.scan_state,
            (SELECT count(*) FROM proposals p WHERE p.source_id=s.id AND p.source_revision=s.current_revision
                 AND p.rejected_at IS NULL AND p.kind='QUOTATION' AND NOT EXISTS
                 (SELECT 1 FROM quote_revisions q WHERE q.proposal_id=p.id AND q.proposal_revision=p.active_revision)) AS pending_count
        FROM sources s JOIN source_revisions r ON r.source_id = s.id AND r.number = s.current_revision
        WHERE s.case_id = :case_id AND (CAST(:cursor AS uuid) IS NULL OR s.id > :cursor)
        ORDER BY s.id LIMIT 26
    """), {"case_id": case_id, "cursor": cursor}).mappings().all()
    return {"items": [dict(row) | {"label_key": pasted_label_key(operation.db, row)} for row in rows[:25]],
            "next_cursor": rows[24].id if len(rows) > 25 else None}


def pasted_label_key(db, source):
    if source.kind not in {"MANUAL_TEXT", "FORM"} or source.label not in {"Untitled quotation", "Pasted text"}:
        return None
    origin = db.execute(text("""
        SELECT input FROM runs
        WHERE source_id=:id AND kind='MANUAL_CAPTURE' AND input->>'source_revision'='1'
        ORDER BY created_at LIMIT 1
    """), {"id": source.id}).scalar()
    if not origin:
        return None
    return "Pasted text" if source.kind == "MANUAL_TEXT" and origin.get("derive_label") else origin.get("system_label")


def paste_result(db, run_id):
    row = db.execute(text("""
        SELECT output, error_code FROM run_attempts
        WHERE run_id=:run AND stage='EXTRACT' AND state IN ('SUCCEEDED','FAILED','SKIPPED')
        ORDER BY attempt DESC LIMIT 1
    """), {"run": run_id}).mappings().first()
    if not row:
        return None
    result = row["output"] or {}
    status = result.get("extraction_status") or ("FAILED" if row["error_code"] else None)
    code = row["error_code"]
    if not code and status in {"FAILED", "UNAVAILABLE"}:
        code = db.execute(text("""
            SELECT error_code FROM provider_calls WHERE run_id=:run AND operation='extract'
                AND error_code IS NOT NULL ORDER BY created_at DESC LIMIT 1
        """), {"run": run_id}).scalar()
    return (result.get("batch") or {}) | {"extraction_status": status, "error_code": code}


def ingestion_issues(db, case_id):
    """Return only evidenced coverage issues from the current source revisions."""
    rows = db.execute(text("""
        SELECT s.id,s.label,s.current_revision,r.id AS run_id,r.state,s.kind
        FROM sources s
        JOIN LATERAL (
            SELECT id,state FROM runs
            WHERE source_id=s.id AND case_id=s.case_id AND input->>'source_revision'=s.current_revision::text
                AND kind IN ('MANUAL_CAPTURE','FILE_CAPTURE') AND input->>'manual_paste' IS DISTINCT FROM 'true'
            ORDER BY created_at DESC,id DESC LIMIT 1
        ) r ON true
        WHERE s.case_id=:case AND s.kind IN ('MANUAL_TEXT','FILE') ORDER BY s.created_at,s.id
    """), {"case": case_id}).mappings()
    issues = []
    for row in rows:
        batch = paste_result(db, row.run_id) or {}
        status = batch.get("extraction_status")
        unresolved = [{"label": item["label"], "target": item["target"]}
                      for item in batch.get("duplicate_references", []) if not item.get("resolved")]
        fragments = [item["label"] for item in batch.get("unresolved_fragments", []) if item.get("label")]
        if row.state in {"QUEUED", "RUNNING", "WAITING_RETRY"}:
            code = "PROCESSING"
        elif row.state in {"FAILED", "CANCELLED"} or status in {"FAILED", "UNAVAILABLE"}:
            code = "EXTRACTION_FAILED"
        elif status == "PARTIAL" or unresolved or fragments:
            code = "PARTIAL_EXTRACTION"
        else:
            continue
        issues.append({"source_id": str(row.id), "source_label": row.label, "source_revision": row.current_revision,
                       "code": code, "unresolved_copies": unresolved, "unresolved_offers": fragments})
    return issues


def rate_snapshot_id(source_id, revision, candidate_id):
    return uuid5(NAMESPACE_URL, f"{source_id}:{revision}:{candidate_id}")


def save_provided_rate(operation, request, case_id, source_id, revision, rate):
    rate_decimal(rate["rate"])
    identity = rate_snapshot_id(source_id, revision, rate["id"])
    inserted = operation.db.execute(text("""
        INSERT INTO fx_snapshots (id,case_id,actor_id,mode,base_currency,quote_currency,rate,effective_date,source_note)
        VALUES (:id,:case,:owner,'PROVIDED',:base_currency,:quote_currency,:rate,NULL,:note)
        ON CONFLICT (id) DO NOTHING
    """), rate | {"id": identity, "case": case_id, "owner": operation.owner_id, "note": rate["evidence"]["excerpt"]})
    if inserted.rowcount:
        record(operation.db, "FX_SNAPSHOT_CREATED", actor_id=operation.owner_id, case_id=case_id,
               resource_id=identity, request_id=operation.request_id, metadata={"mode": "PROVIDED"})
    return identity


class PasteAction(Model):
    mode: Literal["retry", "manual", "rate"]
    rate_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")] | None = None
    previous_run: Annotated[UUID, Field(strict=False)] | None = None


@router.post("/v1/cases/{case_id}/sources/{source_id}/paste-actions")
def paste_action(case_id: UUID, source_id: UUID, payload: PasteAction, request: Request, operation: Operation):
    source = scoped_source(operation, source_id, case_id=case_id, for_update=True)
    case = case_row(operation, case_id)
    if source.kind != "MANUAL_TEXT" or case["archived"]:
        raise HTTPException(409, "This source does not accept pasted text actions.")
    replay = Idempotency.from_request(operation, request, payload.model_dump(mode="json"))
    if replay and (saved := replay.replay()):
        return saved
    latest = operation.db.execute(text("""
        SELECT id, state, input FROM runs WHERE case_id=:case AND source_id=:source
            AND kind='MANUAL_CAPTURE' AND input->>'source_revision'=:revision
            AND input->>'manual_paste' IS DISTINCT FROM 'true'
        ORDER BY created_at DESC, id LIMIT 1
    """), {"case": case_id, "source": source_id, "revision": str(source.current_revision)}).mappings().first()
    if payload.mode == "rate":
        batch = paste_result(operation.db, latest.id) if latest else None
        candidates = (batch or {}).get("rates", [])
        rate = next((item for item in candidates if item["id"] == payload.rate_id), None)
        if rate is None:
            raise HTTPException(404, "Provided rate not found.")
        identity = save_provided_rate(operation, request, case_id, source_id, source.current_revision, rate)
        return idempotent_response(replay, {"id": identity}, status=201)
    if latest and (latest.state in {"QUEUED", "RUNNING", "WAITING_RETRY"} or
                   payload.mode == "retry" and payload.previous_run != latest.id):
        return idempotent_response(replay, accepted(source_id, latest.id) | {"state": latest.state}, status=202)
    parameters = {
        "source_revision": source.current_revision,
        "requirements_number": latest.input.get("requirements_number") if latest else case["requirement_number"],
        "derive_label": bool(latest and latest.input.get("derive_label")),
        "language": latest.input.get("language") if latest else None,
        "paste_batch": True,
    }
    if parameters["requirements_number"] is None:
        parameters["requirements_number"] = case["requirement_number"]
    manual = payload.mode == "manual"
    if manual:
        parameters["manual_paste"] = True
        found = operation.db.execute(text("""
            SELECT p.id FROM proposals p JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=1
            WHERE p.source_id=:source AND p.source_revision=:revision
                AND d.definition->>'manual_paste'='true'
        """), {"source": source_id, "revision": source.current_revision}).scalar()
        if found:
            return idempotent_response(replay, {"proposal_id": found}, status=200)
    try:
        proposal = uuid4() if manual else None
        identity = jobs.enqueue(operation.db, case_id=case_id, source_id=source_id, kind="MANUAL_CAPTURE",
                                payload=parameters, waiting_review=manual, result_ref=proposal, request_id=operation.request_id)
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None
    if manual:
        fields = sources.fields_for(operation.db, case_id, parameters["requirements_number"])
        if not fields:
            raise HTTPException(409, "Publish requirements before entering quotation details.")
        sources.save_draft(operation.db, proposal_id=proposal, run_id=identity, case_id=case_id,
                           source_id=source_id, source_revision=source.current_revision,
                           requirements_number=parameters["requirements_number"],
                           definition={"quotation_label": "Untitled quotation", "label_style": "untitled",
                                       "facts": sources.draft_facts(fields, {}, operation.owner_id), "evidence": [],
                                       "findings": [], "coverage_complete": True, "manual_paste": True,
                                       "extraction_status": "MANUAL"},
                           actor_id=operation.owner_id, reason="Manual review of saved pasted text")
    record(operation.db, "PASTED_QUOTATION_MANUAL" if manual else "PASTED_EXTRACTION_REQUESTED",
           actor_id=operation.owner_id, case_id=case_id, resource_id=source_id, run_id=identity, request_id=operation.request_id)
    return idempotent_response(replay, {"proposal_id": proposal} if manual else accepted(source_id, identity),
                               status=201 if manual else 202)

@router.get("/v1/sources/{source_id}")
def source_view(
    source_id: UUID, operation: Operation,
    revision: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    offset: Annotated[int, Query(ge=0, le=2 * 1024 * 1024)] = 0,
    case_id: UUID | None = None,
):
    source = scoped_source(operation, source_id, case_id=case_id)
    number = revision or source.current_revision
    snapshot = operation.db.execute(text("""
        SELECT number, content, content_hash, media_type, original_name, size_bytes, scan_state,
               actor_id, reason, created_at
        FROM source_revisions WHERE source_id = :id AND number = :revision
    """), {"id": source_id, "revision": number}).mappings().first()
    if snapshot is None:
        raise HTTPException(404, "Source revision not found")
    revision_data = dict(snapshot)
    content = revision_data.pop("content")

    artifact = verified_document(operation, source_id, number) if snapshot.scan_state == "CLEAN" else None
    if artifact is not None:
        content = artifact.normalized_text
    value = content.decode("utf-8") if content is not None else ""
    limit = 8192
    runs = operation.db.execute(text("""
        SELECT id, state, result_ref, kind, error_code FROM runs
        WHERE source_id = :id AND case_id = :case_id AND input->>'source_revision' = :revision
        ORDER BY (kind IN ('MANUAL_CAPTURE','FILE_CAPTURE') AND input->>'manual_paste' IS DISTINCT FROM 'true') DESC, created_at DESC, id LIMIT 25
    """), {"id": source_id, "case_id": source.case_id, "revision": str(number)}).mappings().all()
    matches = operation.db.execute(text("""
        SELECT s.id, s.label FROM sources s
        JOIN source_revisions v ON v.source_id=s.id AND v.number=s.current_revision
        WHERE s.case_id=:case AND s.id<>:id AND v.content_hash=:hash
        ORDER BY s.created_at LIMIT 5
    """), {"case": source.case_id, "id": source_id, "hash": snapshot.content_hash}).mappings().all()
    extraction = paste_result(operation.db, runs[0].id) if runs and source.kind == "MANUAL_TEXT" else None
    for candidate in (extraction or {}).get("rates", []):
        candidate["snapshot_id"] = rate_snapshot_id(source_id, number, candidate["id"])
    proposals = operation.db.execute(text("""
        SELECT p.id, p.active_revision, p.rejected_at, d.definition->>'quotation_label' AS label,
               d.definition->>'label_style' AS label_style, d.definition->>'manual_paste' = 'true' AS manual,
               q.id IS NOT NULL AS confirmed
        FROM proposals p JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=p.active_revision
        LEFT JOIN quote_revisions q ON q.proposal_id=p.id AND q.proposal_revision=p.active_revision
        JOIN runs r ON r.id=p.run_id
        WHERE p.case_id=:case AND p.source_id=:source AND p.source_revision=:revision
          AND NOT (p.active_revision=1 AND q.id IS NULL AND d.actor_id IS NULL
              AND COALESCE(d.definition->>'extraction_status' IN ('FAILED','UNAVAILABLE'),false)
              AND r.kind='MANUAL_CAPTURE')
        ORDER BY p.rejected_at NULLS FIRST, p.ordinal, p.id LIMIT 25
    """), {"case": source.case_id, "source": source_id, "revision": number}).mappings()
    return dict(source) | {
        "revision": revision_data, "older_revision": number != source.current_revision,
        "text": value[offset:offset + limit], "text_offset": offset,
        "next_offset": offset + limit if offset + limit < len(value) else None,
        "runs": [dict(row) for row in runs],
        "matching_sources": [dict(row) for row in matches],
        "proposals": [dict(row) for row in proposals],
        "extraction": extraction,
        "label_key": pasted_label_key(operation.db, source),
        "document": {
            "text_hash": artifact.text_hash, "parser_version": artifact.parser_version,
            "pages": [{key: page[key] for key in ("page", "start", "end", "method")} |
                      {"preview_available": page["raster"] is not None} for page in artifact.pages],
        } if artifact is not None else None,
    }


def verified_document(operation: Operation, source_id: UUID, revision: int):
    return operation.db.execute(text("""
        SELECT a.normalized_text, a.pages, a.text_hash, a.parser_version
        FROM document_artifacts a
        JOIN source_revisions r ON r.source_id = a.source_id AND r.number = a.source_revision
        JOIN runs ON runs.id = a.run_id AND runs.state IN ('RUNNING','WAITING_REVIEW','SUCCEEDED','FAILED','WAITING_RETRY')
        WHERE a.source_id = :id AND a.source_revision = :revision
          AND r.scan_state = 'CLEAN' AND a.input_hash = r.content_hash
        ORDER BY a.created_at DESC, a.id DESC LIMIT 1
    """), {"id": source_id, "revision": revision}).mappings().first()


@router.get("/v1/sources/{source_id}/pages/{page}")
def page_preview(
    source_id: UUID, page: Annotated[int, Field(ge=1, le=20)], operation: Operation,
    revision: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    case_id: UUID | None = None,
):
    source = scoped_source(operation, source_id, case_id=case_id)
    document = verified_document(operation, source_id, revision or source.current_revision)
    if document is None or len(document.pages) < page:
        raise HTTPException(404, "Page preview not available")
    raster = document.pages[page - 1]["raster"]
    if raster is None:
        raise HTTPException(404, "Page preview not available")
    path = spool.derivative_path(UUID(raster["storage_key"]))
    try:
        with spool.directory(path.parent) as folder:
            data = spool.bounded_read(folder, path.name, spool.MAX_RASTER)
        if len(data) != raster["bytes"] or sha256(data).hexdigest() != raster["sha256"]:
            raise StageFailure("ARTIFACT_INVALID")
        spool.raster_dimensions(data)
    except (OSError, StageFailure):
        raise HTTPException(409, "The saved page preview is unavailable") from None
    return Response(content=data, media_type="image/jpeg", headers={
        "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'; sandbox",
    })
