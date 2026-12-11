from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BeforeValidator, Field, StringConstraints, model_validator
import re
from sqlalchemy import text

from app.api.cases import REASON, case_row
from app.api.common import Idempotency, Operation, idempotent_response
from app.api.sources import accepted
from app.audit.events import record
from app.domain.fx import rate_decimal
from app.domain.rules import Currency, Model
from app.processing import jobs

router = APIRouter(prefix="/v1")
FIELDS = ("id, case_id, mode, base_currency, quote_currency, rate, effective_date, "
          "source_note, source_url, response_hash, recorded_at")


def calendar_date(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError("Use an effective date in YYYY-MM-DD format")


class LocalRate(Model):
    mode: Literal["PROVIDED", "MANUAL"]
    base_currency: Currency
    quote_currency: Currency
    rate: Annotated[str, StringConstraints(max_length=27)]
    effective_date: Annotated[date, BeforeValidator(calendar_date)] | None = None
    source_note: REASON

    @model_validator(mode="after")
    def valid(self):
        rate_decimal(self.rate)
        if self.base_currency == self.quote_currency:
            raise ValueError("Choose distinct currencies")
        if self.mode == "MANUAL" and self.effective_date is None:
            raise ValueError("A manual rate requires an effective date")
        if self.effective_date is not None and self.effective_date > datetime.now(timezone.utc).date():
            raise ValueError("The rate date cannot be in the future")
        return self


class ExternalRate(Model):
    mode: Literal["EXTERNAL"]
    provider: Literal["ECB", "TRM"]
    base_currency: Currency
    quote_currency: Currency

    @model_validator(mode="after")
    def valid(self):
        pair = ("EUR", "USD") if self.provider == "ECB" else ("USD", "COP")
        if (self.base_currency, self.quote_currency) != pair:
            raise ValueError("The provider does not publish this currency pair")
        return self


def request_external(operation, case_id, request, values, *, reuse_pending=False):
    if reuse_pending:
        pending = operation.db.execute(text("""
            SELECT id FROM runs WHERE case_id=:case AND kind='FX_EXTERNAL'
              AND state IN ('QUEUED','RUNNING','WAITING_RETRY')
              AND input->>'provider'=:provider
            ORDER BY created_at,id LIMIT 1
        """), {"case": case_id, "provider": values["provider"]}).scalar()
        if pending:
            return pending
    try:
        run_id = jobs.enqueue(operation.db, kind="FX_EXTERNAL", case_id=case_id,
                              payload=values, request_id=operation.request_id)
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None
    record(operation.db, "FX_REQUESTED", actor_id=operation.owner_id, case_id=case_id,
           run_id=run_id, request_id=operation.request_id)
    return run_id


@router.post("/cases/{case_id}/fx-snapshots", status_code=201)
def add(case_id: UUID, payload: Annotated[LocalRate | ExternalRate, Field(discriminator="mode")],
        operation: Operation, request: Request):
    case = case_row(operation, case_id)
    values = payload.model_dump(mode="json")
    replay = Idempotency.from_request(operation, request, values)
    if replay and (saved := replay.replay()):
        return saved
    if case["archived"]:
        raise HTTPException(409, "Reopen the case to add an exchange rate")
    if isinstance(payload, ExternalRate):
        run_id = request_external(operation, case_id, request, values)
        return idempotent_response(replay, accepted(case_id, run_id), status=202)
    identifier = uuid4()
    item = operation.db.execute(text(f"""
        INSERT INTO fx_snapshots (id, case_id, actor_id, mode, base_currency, quote_currency, rate, effective_date,
                                  source_note)
        VALUES (:id, :case, :owner, :mode, :base_currency, :quote_currency, :rate, :effective_date, :source_note)
        RETURNING {FIELDS}
    """), payload.model_dump() | {"id": identifier, "case": case_id, "owner": operation.owner_id}).mappings().one()
    record(operation.db, "FX_SNAPSHOT_CREATED", actor_id=operation.owner_id, case_id=case_id,
           resource_id=identifier, request_id=operation.request_id, metadata={"mode": payload.mode})
    return idempotent_response(replay, surface(item), status=201)


def surface(item):
    return dict(item) | {"schema_version": "2.0.0"}


@router.get("/cases/{case_id}/fx-snapshots")
def rates(case_id: UUID, operation: Operation, cursor: UUID | None = None):
    case_row(operation, case_id)
    rows = operation.db.execute(text(f"""
        SELECT {FIELDS} FROM fx_snapshots
        WHERE case_id=:case AND (CAST(:cursor AS uuid) IS NULL OR id>:cursor)
        ORDER BY id LIMIT 101
    """), {"case": case_id, "cursor": cursor}).mappings().all()
    return {"items": [surface(item) for item in rows[:100]], "next_cursor": rows[99].id if len(rows) > 100 else None}


@router.get("/fx-snapshots/{snapshot_id}")
def detail(snapshot_id: UUID, operation: Operation):
    selected = ", ".join("f." + name.strip() for name in FIELDS.split(","))
    item = operation.db.execute(text(f"""
        SELECT {selected} FROM fx_snapshots f JOIN cases c ON c.id=f.case_id AND c.owner_id=:owner
        WHERE f.id=:id
    """), {"id": snapshot_id, "owner": operation.owner_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Exchange rate not found")
    return surface(item)
