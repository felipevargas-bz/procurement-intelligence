"""Persist usage reservations before crossing the provider boundary."""

from dataclasses import dataclass
from hashlib import sha256
from time import monotonic
from uuid import UUID, uuid4
import json

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.config import ProviderSettings
from app.ai.evidence import TextExcerpt
from app.ai.transport import PROMPT_VERSION, SCHEMA_VERSION, Prepared, Provider, ProviderFailure
from app.processing import jobs
from app.processing.worker import Context


@dataclass(frozen=True)
class Reservation:
    id: UUID
    result: object | None = None
    reused: bool = False


def price(settings: ProviderSettings, input_tokens: int, output_tokens: int) -> int:
    amount = input_tokens * settings.input_microusd_per_million
    amount += output_tokens * settings.output_microusd_per_million
    return (amount + 999_999) // 1_000_000


def digest(request: Prepared, settings: ProviderSettings):
    sources = []
    for item in request.context:
        anchor = (item.start, item.text_hash) if isinstance(item, TextExcerpt) else (item.page, item.digest)
        sources.append((item.handle, str(item.source_id), item.source_revision, item.source_hash, anchor))
    value = {"origin": settings.origin, "operation": request.operation, "body": request.body,
             "prompt_version": PROMPT_VERSION, "schema_version": SCHEMA_VERSION, "sources": sources}
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reserve(context: Context, prepared: Prepared, settings: ProviderSettings):
    key = digest(prepared, settings)
    estimated = price(settings, prepared.input_tokens, prepared.output_tokens)
    with context.engine.begin() as db:
        jobs.require_lease(db, context.lease)
        values = {"run": context.lease.run_id, "fingerprint": key, "operation": prepared.operation}
        previous = db.execute(text("""
            SELECT id, result FROM provider_calls
            WHERE run_id = :run AND input_fingerprint = :fingerprint AND state = 'COMPLETED'
            ORDER BY created_at LIMIT 1
        """), values).mappings().first()
        if previous is not None:
            return Reservation(previous.id, previous.result, True)

        unresolved = db.execute(text("""
            SELECT count(*) FROM provider_calls p
            WHERE p.run_id = :run
              AND (p.input_fingerprint = :fingerprint OR p.operation = 'prepare_setup' AND :operation = 'prepare_setup')
              AND p.state IN ('RESERVED','UNCERTAIN')
              AND NOT EXISTS (
                  SELECT 1 FROM run_events e WHERE e.run_id = p.run_id AND e.event = 'RETRY_REQUESTED'
                  AND e.created_at > COALESCE(p.finished_at, p.created_at)
              )
        """), values).scalar_one()
        if unresolved:
            raise ProviderFailure("PROVIDER_OUTCOME_UNKNOWN", uncertain=True, retry=True)

        totals = db.execute(text("""
            SELECT count(*) AS calls, count(*) FILTER (WHERE operation = 'interpret_pages') AS vision,
                COALESCE(sum(COALESCE(input_tokens, estimated_input) + COALESCE(output_tokens, estimated_output)),0) AS tokens,
                COALESCE(sum(COALESCE(used_microusd, estimated_microusd)),0) AS money
            FROM provider_calls WHERE run_id = :run
        """), values).mappings().one()
        if (
            totals.calls >= settings.max_calls or
            prepared.operation == "interpret_pages" and totals.vision >= settings.max_vision_calls or
            totals.tokens + prepared.input_tokens + prepared.output_tokens > settings.max_run_tokens or
            totals.money + estimated > settings.max_run_microusd
        ):
            raise ProviderFailure("AI_BUDGET_EXCEEDED")

        identifier = uuid4()
        db.execute(text("""
            INSERT INTO provider_calls (id, run_id, generation, operation, model, prompt_version, schema_version,
                input_fingerprint, state, estimated_input, estimated_output, estimated_microusd)
            VALUES (:id, :run, :generation, :operation, :model, :prompt, :schema,
                    :fingerprint, 'RESERVED', :input, :output, :cost)
        """), values | {
            "id": identifier, "generation": context.lease.generation, "operation": prepared.operation,
            "model": prepared.model, "prompt": PROMPT_VERSION, "schema": SCHEMA_VERSION,
            "input": prepared.input_tokens, "output": prepared.output_tokens, "cost": estimated,
        })
    return Reservation(identifier)


def meter(context: Context, provider: Provider, prepared: Prepared):
    reservation = reserve(context, prepared, provider.settings)
    if reservation.reused:
        return reservation.result
    started = monotonic()
    try:
        context.ensure_active()
        reply = provider.invoke(prepared)
    except ProviderFailure as failure:
        code = failure.code
        state = "UNCERTAIN" if failure.uncertain else "REJECTED"
        charged = 0 if code in {"PROVIDER_RATE_LIMITED", "PROVIDER_UNAVAILABLE", "AI_ENDPOINT_REJECTED"} else None
        finished = {"state": state, "error": code, "used": charged, "input": None,
                    "output": None, "provider_ref": None, "result": None}
    else:
        known = reply.input_tokens is not None and reply.output_tokens is not None
        charged = price(provider.settings, reply.input_tokens, reply.output_tokens) if known else None
        finished = {"state": "COMPLETED", "error": None, "used": charged, "input": reply.input_tokens,
                    "output": reply.output_tokens, "provider_ref": reply.request_id, "result": reply.value}

    with context.engine.begin() as db:
        # Keep billing metadata after cancellation and discard the returned content.
        try:
            jobs.require_lease(db, context.lease)
        except jobs.LeaseLost:
            finished["result"] = None
            if finished["state"] == "COMPLETED":
                finished["state"] = "REJECTED"
                finished["error"] = "LEASE_LOST"
        db.execute(text("""
            UPDATE provider_calls SET state = :state, error_code = :error, used_microusd = :used,
                input_tokens = :input, output_tokens = :output, provider_request_id = :provider_ref,
                result = :result, duration_ms = :duration, finished_at = clock_timestamp()
            WHERE id = :id AND state = 'RESERVED'
        """).bindparams(bindparam("result", type_=JSONB)), finished | {
            "id": reservation.id, "duration": round((monotonic() - started) * 1000),
        })
    context.ensure_active()
    if finished["error"]:
        retry = finished["error"] in {"PROVIDER_OUTCOME_UNKNOWN", "PROVIDER_TEMPORARILY_UNAVAILABLE", "PROVIDER_UNAVAILABLE"} or (
            finished["error"] == "PROVIDER_RATE_LIMITED" and provider.settings.kind != "gemini"
        )
        raise ProviderFailure(finished["error"], uncertain=finished["state"] == "UNCERTAIN",
                              retry=retry)
    return finished["result"]
