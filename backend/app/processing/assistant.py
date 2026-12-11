from functools import partial
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.budget import meter
from app.ai.evidence import TextExcerpt
from app.ai.extraction import reconcile
from app.ai.transport import Provider, ProviderFailure
from app.domain.report import draft_report
from app.ingestion.sources import append_revision, fields_for, save_draft
from app.processing.worker import Context, Plan, Result, Stage, StageFailure


def excerpts(db, context):
    retained = []
    for index, reference in enumerate(context.lease.payload["sources"]):
        source = db.execute(text("""
            SELECT r.content, r.content_hash, r.scan_state
            FROM sources s JOIN source_revisions r ON r.source_id=s.id
            WHERE s.id=:id AND s.case_id=:case AND r.number=:revision
        """), {"id": reference["id"], "case": context.lease.case_id, "revision": reference["revision"]}).mappings().first()
        if source is None:
            raise StageFailure("EVIDENCE_INVALID")
        content, digest = source.content, source.content_hash
        if content is None and source.scan_state == "CLEAN":
            prepared = db.execute(text("""
                SELECT normalized_text, text_hash FROM document_artifacts
                WHERE source_id=:id AND source_revision=:revision AND input_hash=:hash
                ORDER BY created_at DESC LIMIT 1
            """), {"id": reference["id"], "revision": reference["revision"], "hash": source.content_hash}).mappings().first()
            if prepared:
                content, digest = prepared.normalized_text, prepared.text_hash
        if content is None or sha256(content).hexdigest() != digest:
            raise StageFailure("EVIDENCE_INVALID")
        retained.append(TextExcerpt(f"source{index + 1}", UUID(reference["id"]), reference["revision"],
                                    source.content_hash, digest, content.decode("utf-8")[:1600]))
    return retained


def answer_row(db, context, answer, evidence, proposal_id):
    db.execute(text("""
        INSERT INTO assistant_messages (id, case_id, run_id, role, body, evidence, proposal_id)
        VALUES (:id, :case, :run, 'ASSISTANT', :body, :evidence, :proposal)
    """).bindparams(bindparam("evidence", type_=JSONB)), {
        "id": uuid4(), "case": context.lease.case_id, "run": context.lease.run_id, "body": answer,
        "evidence": evidence, "proposal": proposal_id,
    })


def respond(context: Context, _previous: dict, *, provider: Provider | None):
    lease = context.lease
    if provider is None:
        raise StageFailure("AI_NOT_CONFIGURED", retryable=True)
    with context.engine.connect() as db:
        instruction = db.execute(text("""
            SELECT body FROM assistant_messages WHERE run_id=:id AND case_id=:case AND role='OWNER'
        """), {"id": lease.run_id, "case": lease.case_id}).scalar_one()
        fields = fields_for(db, lease.case_id, lease.payload["requirements_number"])
        selected = excerpts(db, context)
        summary = None
        if lease.payload.get("analysis_id"):
            validation = db.execute(text("""
                SELECT a.id,a.manifest,a.input_hash,r.result,r.result_hash
                FROM analyses a JOIN analysis_results r ON r.analysis_id=a.id
                WHERE a.id=:id AND a.case_id=:case
            """), {"id": lease.payload["analysis_id"], "case": lease.case_id}).mappings().first()
            if validation is None:
                raise StageFailure("EVIDENCE_INVALID")
            entries = draft_report(validation)["supplier_question_drafts"]
            summary = json.dumps(entries, ensure_ascii=False)[:4000]
    action = lease.payload["action"]
    operation = {
        "ORGANIZE": "extract", "REVISE": "revise_proposal", "ASK": "answer_with_evidence",
        "DRAFT_QUESTIONS": "answer_with_evidence", "PROPOSE_REQUIREMENTS": "propose_requirements",
    }[action]
    try:
        prepared = provider.prepare(
            operation, fields, selected, instruction=instruction, untrusted_summary=summary,
            language=lease.payload.get("language", "en"),
        )
        result = meter(context, provider, prepared)
    except ProviderFailure as failure:
        raise StageFailure(failure.code, retryable=failure.retry,
                           transient=failure.retry and not failure.uncertain) from None
    if operation == "answer_with_evidence":
        return Result({"provider_status": "COMPLETED"}, write=partial(
            answer_row, context=context, answer=result["answer"], evidence=result["evidence"], proposal_id=None,
        ))
    kind = "REQUIREMENTS" if action == "PROPOSE_REQUIREMENTS" else "QUOTATION"
    if kind == "REQUIREMENTS":
        draft = {"requirements": result, "facts": [], "evidence": [], "findings": []}
    elif result:
        draft = reconcile(fields, [("MODEL", candidate) for candidate in result])[0]
    else:
        raise StageFailure("AI_NO_PROPOSAL")

    identity = UUID(lease.payload["proposal_id"]) if action == "REVISE" else uuid4()
    draft["coverage_complete"] = False
    draft["findings"].append({"code": "ASSISTANT_CONTEXT_LIMIT", "detail": "The assistant used selected excerpts. Review the full source before confirming."})

    def commit(db):
        current = db.execute(text("""
            SELECT requirement_number FROM cases WHERE id=:id AND NOT archived FOR UPDATE
        """), {"id": lease.case_id}).mappings().first()
        if current is None or current.requirement_number != lease.payload["requirements_number"]:
            raise StageFailure("VERSION_CONFLICT")
        for reference in lease.payload["sources"]:
            revision = db.execute(text("SELECT current_revision FROM sources WHERE id=:id AND case_id=:case"),
                                  {"id": reference["id"], "case": lease.case_id}).scalar()
            if revision != reference["revision"]:
                raise StageFailure("VERSION_CONFLICT")
        source = lease.payload["sources"][0]
        if action == "REVISE":
            item = db.execute(text("""
                SELECT p.id, p.active_revision, p.rejected_at, r.definition
                FROM proposals p JOIN proposal_revisions r ON r.proposal_id=p.id AND r.number=p.active_revision
                WHERE p.id=:id AND p.case_id=:case AND p.kind='QUOTATION' FOR UPDATE OF p
            """), {"id": identity, "case": lease.case_id}).mappings().first()
            if item is None or item.active_revision != lease.payload["proposal_revision"] or item.rejected_at:
                raise StageFailure("VERSION_CONFLICT")
            existing = {fact["field"]: fact for fact in item.definition.get("facts", [])}
            draft["facts"] = [existing.get(fact["field"], fact) if fact["status"] == "UNKNOWN" else fact
                              for fact in draft["facts"]]
            kept = {evidence["id"]: evidence for evidence in item.definition.get("evidence", [])}
            kept.update({evidence["id"]: evidence for evidence in draft["evidence"]})
            draft["evidence"] = list(kept.values())
            draft["additional_details"] = item.definition.get("additional_details", [])
            append_revision(db, item, draft, "Owner requested assistant revision", None, lease.run_id)
        else:
            save_draft(db, proposal_id=identity, run_id=lease.run_id, case_id=lease.case_id,
                       source_id=UUID(source["id"]), source_revision=source["revision"],
                       requirements_number=lease.payload["requirements_number"], definition=draft,
                       actor_id=None, reason="Owner requested assistant proposal", kind=kind)
        answer_row(db, context, "A proposal is ready to review.", [], identity)

    return Result({"result_ref": str(identity), "review_required": True}, write=commit)


def assistant_plan(provider: Provider | None):
    return Plan((Stage("ASSISTANT", "assistant-1", partial(respond, provider=provider)),))
