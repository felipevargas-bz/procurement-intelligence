"""Test durable provider reservations with genuine PostgreSQL and a fake transport."""

from dataclasses import replace
import json
from uuid import uuid4

import httpx
from sqlalchemy import text

from app.ai.budget import meter
from app.ai.config import ProviderSettings
from app.ai.evidence import TextExcerpt
from app.ai.transport import Provider, ProviderFailure
from app.config import database_url
from app.db import connect
from app.domain.rules import FieldDefinition
from app.processing import jobs
from app.processing.worker import Context


class Raw(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield json.dumps({
            "choices": [{"finish_reason": "stop", "message": {"content": '{"proposals":[]}'}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 40},
        }).encode()


def verify():
    engine = connect(database_url())
    settings = ProviderSettings("https://provider.example", "text-test", None, "x" * 32,
                                max_calls=2, input_microusd_per_million=1_000_000,
                                output_microusd_per_million=2_000_000)
    calls = []
    owner_field = FieldDefinition(key="sku", label="SKU", type="text", report_if_missing=True)

    def mocked(request):
        calls.append(request.url.host)
        if len(calls) == 1:
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=Raw())

    provider = Provider(settings, transport=httpx.MockTransport(mocked))
    item = TextExcerpt("one", uuid4(), 1, "0" * 64, "0" * 64, "Synthetic evidence")

    def new_context():
        with engine.begin() as db:
            case_id = db.execute(text("SELECT id FROM cases ORDER BY created_at LIMIT 1")).scalar_one()
            run = jobs.enqueue(db, case_id=case_id, kind="SYNTHETIC_PROVIDER", payload={})
            lease = jobs.claim(db, uuid4())
            assert lease.run_id == run
        return Context(engine, lease)

    def expected(context, provider, prepared, code):
        try:
            meter(context, provider, prepared)
        except ProviderFailure as failure:
            assert failure.code == code, failure.code
        else:
            raise AssertionError(f"Expected provider failure {code}")

    context = new_context()
    fields = {owner_field.key: owner_field}
    first = provider.prepare("extract", fields, [item])
    expected(context, provider, first, "PROVIDER_OUTCOME_UNKNOWN")
    expected(context, provider, first, "PROVIDER_OUTCOME_UNKNOWN")
    assert len(calls) == 1

    second = provider.prepare("extract", fields, [replace(item, start=400)])
    assert meter(context, provider, second) == []
    assert meter(context, provider, second) == []
    assert len(calls) == 2
    third = provider.prepare("extract", fields, [replace(item, start=500)])
    expected(context, provider, third, "AI_BUDGET_EXCEEDED")
    assert len(calls) == 2
    with engine.begin() as db:
        rows = db.execute(text("""
            SELECT state, estimated_microusd, used_microusd, input_tokens, output_tokens FROM provider_calls
            WHERE run_id = :id ORDER BY created_at
        """), {"id": context.lease.run_id}).all()
        assert rows[0].state == "UNCERTAIN" and rows[0].estimated_microusd > 0 and rows[0].used_microusd is None
        assert rows[1].state == "COMPLETED" and rows[1].used_microusd == 110
        assert (rows[1].input_tokens, rows[1].output_tokens) == (30, 40)
        jobs.finish(db, context.lease, "SUCCEEDED")

    limited = Provider(replace(settings, max_run_microusd=1), transport=httpx.MockTransport(mocked))
    context = new_context()
    expected(context, limited, first, "AI_BUDGET_EXCEEDED")
    assert len(calls) == 2
    with engine.begin() as db:
        jobs.finish(db, context.lease, "FAILED", error="AI_BUDGET_EXCEEDED")
    context = new_context()
    def cancel_during_call(_request):
        with engine.begin() as db:
            db.execute(text("""
                UPDATE runs SET state='CANCELLED',generation=generation+1,lease_owner=NULL,lease_expires_at=NULL
                WHERE id=:id
            """), {"id": context.lease.run_id})
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=Raw())

    cancelled = Provider(settings, transport=httpx.MockTransport(cancel_during_call))
    try:
        meter(context, cancelled, first)
    except jobs.LeaseLost:
        pass
    else:
        raise AssertionError("The provider result survived cancellation")
    with engine.connect() as db:
        row = db.execute(text("""
            SELECT state, result, used_microusd FROM provider_calls WHERE run_id=:id
        """), {"id": context.lease.run_id}).mappings().one()
        assert row.state == "REJECTED" and row.result is None and row.used_microusd == 110
    print("Cancellation discarded model data while preserving billing metadata.")
    print("PostgreSQL call/cost limits, prior response reuse and uncertain usage reservations passed.")


verify()
