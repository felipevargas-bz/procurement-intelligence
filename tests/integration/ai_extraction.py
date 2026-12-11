"""Use stored OCR from the real parser with deterministic provider responses."""

from functools import partial
import json
from uuid import uuid4

import httpx
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.config import ProviderSettings
from app.ai.extraction import process
from app.ai.transport import Provider
from app.config import database_url
from app.db import connect
from app.processing import jobs
from app.processing.worker import Context


class Raw(httpx.AsyncByteStream):
    def __init__(self, value):
        self.value = value

    async def __aiter__(self):
        yield json.dumps(self.value).encode()


def verify():
    engine = connect(database_url())

    def setup():
        with engine.begin() as db:
            original = db.execute(text("""
                SELECT a.id, a.source_id, a.source_revision, s.case_id, s.created_by
                FROM document_artifacts a JOIN sources s ON s.id=a.source_id
                WHERE s.label='Offline test offer-c-scan.pdf' ORDER BY a.created_at DESC LIMIT 1
            """)).mappings().one()
            case = uuid4()
            db.execute(text("""
                INSERT INTO cases (id, owner_id, title, description, comparison_currency)
                VALUES (:id, :owner, 'Synthetic AI extraction', '', 'USD')
            """), {"id": case, "owner": original.created_by})
            fields = {"schema_version": "2.0.0", "rules": [], "preferences": [], "fields": [
                {"key": "capacity", "label": "Capacity", "type": "integer", "report_if_missing": True},
                {"key": "warranty", "label": "Warranty", "type": "integer", "report_if_missing": True},
            ]}
            db.execute(text("""
                INSERT INTO requirement_revisions (id, case_id, number, definition, reason)
                VALUES (:id, :case_id, 1, :def, 'Synthetic test')
            """).bindparams(bindparam("def", type_=JSONB)), {"id": uuid4(), "case_id": case, "def": fields})
            new_source = uuid4()
            db.execute(text("""
                INSERT INTO sources (id, case_id, kind, label, current_revision, created_by)
                VALUES (:id, :case, 'FILE', 'OCR comparison test', 1, :owner)
            """), {"id": new_source, "case": case, "owner": original.created_by})
            db.execute(text("""
                INSERT INTO source_revisions (source_id, number, storage_key, content_hash, media_type, size_bytes,
                    scan_state, scan_metadata, actor_id, reason)
                SELECT :id, 1, storage_key, content_hash, media_type, size_bytes, scan_state, scan_metadata,
                    actor_id, 'Synthetic test'
                FROM source_revisions WHERE source_id = :orig AND number = :revision
            """), {"id": new_source, "orig": original.source_id, "revision": original.source_revision})
            run = jobs.enqueue(db, kind="SYNTHETIC_EXTRACTION", case_id=case, source_id=new_source,
                               payload={"source_revision": 1, "requirements_number": 1})
            artifact = uuid4()
            db.execute(text("""
                INSERT INTO document_artifacts (id, run_id, source_id, source_revision, parser_version,
                    input_hash, text_hash, normalized_text, pages)
                SELECT :id, :run, :source, 1, parser_version, input_hash, text_hash, normalized_text, pages
                FROM document_artifacts WHERE id = :orig
            """), {"id": artifact, "run": run, "source": new_source, "orig": original.id})
            lease = jobs.claim(db, uuid4())
            assert lease.run_id == run
        return Context(engine, lease), {"PARSE_OCR": {"artifact_id": str(artifact)}}

    def fixture(request, expected, timeout=False):
        assert request.url.host == "provider.example"
        body = json.loads(request.content)
        if body["model"] == "vision-test":
            if timeout:
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            content = body["messages"][1]["content"]
            assert len([item for item in content if item["type"] == "image_url"]) == 1
            assert content[2]["image_url"]["url"].startswith("data:image/jpeg;base64,")
            value, handle, start, end, excerpt = expected, "page1", None, None, f"{expected} kW COP"
        else:
            data = json.loads(body["messages"][1]["content"])
            chunk = data["untrusted_text"][0]
            literal = "1250 kW COP"
            start, value, handle, excerpt = chunk["text"].index(literal), 1250, chunk["handle"], literal
            end = start + len(literal)
        result = {"proposals": [{
            "label": "Quotation C",
            "facts": [{"field": "capacity", "status": "KNOWN", "value": value, "reason": None,
                       "evidence_refs": ["capacity"]}],
            "evidence": [{"id": "capacity", "handle": handle, "excerpt": excerpt, "start": start, "end": end}],
        }]}
        response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}]}
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=Raw(response))

    for target, vision, timeout, outcome in (
        (1250, "vision-test", False, "KNOWN"),
        (1700, "vision-test", False, "CONFLICT"),
        (1250, None, False, "KNOWN"),
        (1250, "vision-test", True, "KNOWN"),
    ):
        context, previous = setup()
        provider = Provider(ProviderSettings("https://provider.example", "text-test", vision, "t" * 32),
                            transport=httpx.MockTransport(partial(fixture, expected=target, timeout=timeout)))
        result = process(context, previous, provider=provider)
        if outcome == "CONFLICT":
            # Emulate loss of the process before its write transaction. Saved provider results must be reused.
            result = process(context, previous, provider=provider)

        with engine.begin() as db:
            jobs.require_lease(db, context.lease)
            result.write(db)
            jobs.finish(db, context.lease, "WAITING_REVIEW")
            stored = db.execute(text("""
                SELECT r.definition FROM proposal_revisions r JOIN proposals p ON p.id = r.proposal_id
                WHERE p.run_id = :id
            """), {"id": context.lease.run_id}).scalar_one()
            calls = db.execute(text("SELECT count(*) FROM provider_calls WHERE run_id=:id"),
                               {"id": context.lease.run_id}).scalar_one()
        assert calls == (1 if vision is None else 2), calls
        assert stored["facts"][0]["status"] == outcome
        if outcome == "CONFLICT":
            assert [option["value"] for option in stored["facts"][0]["alternatives"]] == [1250, 1700]
        assert stored["facts"][1]["status"] == "UNKNOWN"
        assert stored["coverage_complete"] is bool(vision and not timeout)
        if timeout:
            assert any(item["code"] == "PROVIDER_OUTCOME_UNKNOWN" for item in stored["findings"])
        if not vision:
            assert stored["coverage"]["pages"][0]["code"] == "AI_VISION_UNAVAILABLE"
    print("Stored OCR and selected vision agreement/conflict, missing fact, partial coverage, timeout and call reuse passed.")


verify()
