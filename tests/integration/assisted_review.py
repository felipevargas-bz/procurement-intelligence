"""Exercise an assisted revision and confirmation evidence scope with PostgreSQL."""

import json
from uuid import uuid4

import httpx
from fastapi import HTTPException, Request
from sqlalchemy import text

from app.ai.config import ProviderSettings
from app.ai.transport import Provider
from app.api.dependencies import OwnerOperation
from app.api.review import Confirmation, confirm, proposal
from app.config import database_url
from app.db import connect
from app.ingestion.sources import save_draft
from app.processing import jobs
from app.processing.assistant import respond
from app.processing.worker import Context


class Raw(httpx.AsyncByteStream):
    def __init__(self, value):
        self.value = value

    async def __aiter__(self):
        yield json.dumps(self.value).encode()


def verify():
    engine = connect(database_url())
    with engine.begin() as db:
        case = db.execute(text("""
            SELECT id, owner_id, requirement_number FROM cases WHERE title LIKE 'Quote review %'
            ORDER BY created_at DESC LIMIT 1
        """)).mappings().one()
        source = db.execute(text("""
            SELECT id, current_revision FROM sources WHERE label = 'Stale requirement form' AND case_id=:id
        """), {"id": case.id}).mappings().one()
        original = uuid4()
        review = jobs.enqueue(db, case_id=case.id, source_id=source.id, kind="OWNER_REVIEW",
                              payload={"source_revision": source.current_revision}, waiting_review=True)
        initial = {"facts": [
            {"field":"memory_gb","status":"UNKNOWN","value":None,"evidence_refs":[],"reason":"Pending review"},
            {"field":"warranty","status":"UNKNOWN","value":None,"evidence_refs":[],"reason":"Unknown warranty"},
        ],"evidence":[],"findings":[]}
        save_draft(db, proposal_id=original, run_id=review, case_id=case.id, source_id=source.id,
                   source_revision=source.current_revision, requirements_number=case.requirement_number,
                   definition=initial, actor_id=case.owner_id, reason="Synthetic correction draft")
        run = jobs.enqueue(db, case_id=case.id, source_id=source.id, kind="ASSISTANT", payload={
            "action": "REVISE", "sources": [{"id": str(source.id), "revision": source.current_revision}],
            "proposal_id": str(original), "proposal_revision": 1, "requirements_number": case.requirement_number,
        })
        db.execute(text("""
            INSERT INTO assistant_messages (id,case_id,run_id,role,body,proposal_id)
            VALUES (:id,:case,:run,'OWNER','Read existing values only',:proposal)
        """), {"id": uuid4(), "case": case.id, "run": run, "proposal": original})
        lease = jobs.claim(db, uuid4())
        assert lease.run_id == run

    def mocked(request):
        body = json.loads(request.content)
        excerpt = json.loads(body["messages"][1]["content"])["untrusted_text"][0]
        start = excerpt["text"].index("32")
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=Raw({
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"proposals": [{
                "label": "Verified form", "facts": [{"field": "memory_gb", "status": "KNOWN", "value": 32,
                                                    "reason": None, "evidence_refs": ["value"]}],
                "evidence": [{"id": "value", "handle": excerpt["handle"], "excerpt": "32",
                              "start": start, "end": start+2}],
            }]})}}],
        }))

    provider = Provider(ProviderSettings("https://provider.example","test-model",None,"x"*32),
                        transport=httpx.MockTransport(mocked))
    stage = respond(Context(engine, lease), {}, provider=provider)
    with engine.begin() as db:
        stage.write(db)
        jobs.finish(db, lease, "WAITING_REVIEW")
        operation = OwnerOperation(db, case.owner_id, "synthetic-owner", uuid4())
        edited = proposal(operation, original)
        assert edited.active_revision == 2 and edited.definition["facts"][0]["value"] == 32
        assert edited.definition["facts"][1]["status"] == "UNKNOWN"
        assert db.execute(text("SELECT id FROM quotes WHERE proposal_id=:id"), {"id": original}).scalar() is None

        foreign = db.execute(text("""
            SELECT s.id, r.number, r.content_hash FROM sources s JOIN source_revisions r ON r.source_id=s.id
            WHERE s.case_id<>:case AND r.content IS NOT NULL AND r.size_bytes>0 LIMIT 1
        """), {"case": case.id}).mappings().one()
        invalid = uuid4()
        invalid_run = jobs.enqueue(db, case_id=case.id, source_id=source.id, kind="OWNER_REVIEW",
                                   payload={"source_revision": source.current_revision}, waiting_review=True)
        definition = edited.definition
        reference = definition["evidence"][0]
        reference.update(source_id=str(foreign.id), source_revision=foreign.number, source_hash=foreign.content_hash)
        save_draft(db, proposal_id=invalid, run_id=invalid_run, case_id=case.id, source_id=source.id,
                   source_revision=source.current_revision, requirements_number=case.requirement_number,
                   definition=definition, actor_id=case.owner_id, reason="Synthetic foreign evidence probe")

    with engine.begin() as db:
        request = Request({"type": "http", "scheme": "http", "server": ("localhost", 8000), "path": "/v1/test",
                           "method": "POST", "headers": [(b"if-match", b'"1"')]})
        operation = OwnerOperation(db, case.owner_id, "synthetic-owner", uuid4())
        try:
            confirm(invalid, Confirmation(reviewed_evidence_ids=[reference["id"]], acknowledged_findings=[]),
                    operation, request)
        except HTTPException as failure:
            assert failure.status_code == 422 and failure.detail == "A source reference could not be verified"
        else:
            raise AssertionError("Confirmation accepted evidence from an unrelated case")
    print("Assistant draft revision preserved unknowns and confirmation rejected cross-case evidence.")


verify()
