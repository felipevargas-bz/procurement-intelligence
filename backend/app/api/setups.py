"""Owner-scoped purchase drafts and atomic comparison confirmation."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.api.cases import case_row, requirement_at
from app.api.common import Idempotency, Operation, idempotent_response, json_response, require_version
from app.domain.rules import Currency, Model
from app.domain.setup import Purchase, ReviewSetup
from app.domain.setup_records import create_comparison
from app.processing import jobs

router = APIRouter(prefix="/v1/setups")
VISIBLE = """id, purchase, currency, version, edits, proposal, active_run, case_id,
    (SELECT input->>'direct' = 'true' FROM runs WHERE id=purchase_setups.active_run) AS active_direct,
    (SELECT input->>'language' FROM runs WHERE id=purchase_setups.active_run) AS active_language"""


class Intake(Model):
    purchase: Purchase
    currency: Currency
    edits: ReviewSetup | None = None


class Start(Intake):
    generate: bool = True
    confirm_priorities: bool = False
    operation_id: Annotated[UUID, Field(strict=False)] | None = None
    language: Literal["en", "es"] = "en"


def owned(operation: Operation, setup_id: UUID, *, lock: bool = False):
    suffix = " FOR UPDATE" if lock else ""
    row = operation.db.execute(text(f"""
        SELECT {VISIBLE} FROM purchase_setups WHERE id=:id AND owner_id=:owner{suffix}
    """), {"id": setup_id, "owner": operation.owner_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Purchase draft not found")
    return dict(row)


def replay_key(operation, request, data):
    key = Idempotency.from_request(operation, request, data)
    if key is None:
        raise HTTPException(428, "A unique submission key is required")
    return key


def check_open(draft, request):
    if draft["case_id"] is not None:
        raise HTTPException(409, "This draft already created a comparison")
    require_version(request, draft["version"])


@router.get("")
def latest(operation: Operation):
    row = operation.db.execute(text(f"""
        SELECT {VISIBLE} FROM purchase_setups WHERE owner_id=:owner AND case_id IS NULL
        ORDER BY updated_at DESC, id LIMIT 1
    """), {"owner": operation.owner_id}).mappings().first()
    return {"draft": dict(row) if row else None}


@router.get("/{setup_id}")
def get(setup_id: UUID, operation: Operation):
    return owned(operation, setup_id)


@router.post("", status_code=201)
def create(payload: Start, request: Request, operation: Operation):
    values = payload.model_dump(mode="json", exclude_none=True)
    if not payload.confirm_priorities:
        values.pop("confirm_priorities", None)
    if "operation_id" not in values:
        values.pop("language", None)
        values.pop("generate", None)
    key = replay_key(operation, request, values)
    if replay := key.replay():
        if getattr(payload, "operation_id", None):
            draft = owned(operation, payload.operation_id)
            return json_response(draft, status=201, version=draft["version"])
        return replay
    direct_id = getattr(payload, "operation_id", None)
    identifier = direct_id or uuid4()
    inserted = operation.db.execute(text("""
        INSERT INTO purchase_setups (id,owner_id,purchase,currency,edits)
        VALUES (:id,:owner,:purchase,:currency,:edits)
        ON CONFLICT (id) DO NOTHING
    """).bindparams(bindparam("edits", type_=JSONB)), values | {
        "id": identifier, "owner": operation.owner_id, "edits": values.get("edits"),
    })
    draft = owned(operation, identifier, lock=True)
    if not inserted.rowcount:
        if draft["purchase"] != payload.purchase or draft["currency"] != payload.currency or (
            payload.generate and draft["active_language"] != payload.language
        ):
            raise HTTPException(409, "This creation operation has different purchase details")
    elif direct_id and payload.generate:
        draft = queue(operation, draft, payload.language, direct=True, confirm_priorities=payload.confirm_priorities)
    return idempotent_response(key, draft, status=201, version=draft["version"])


@router.patch("/{setup_id}")
def update(setup_id: UUID, payload: Intake, request: Request, operation: Operation):
    draft = owned(operation, setup_id, lock=True)
    values = payload.model_dump(mode="json", exclude_none=True)
    key = replay_key(operation, request, values)
    if replay := key.replay():
        return replay
    check_open(draft, request)
    require_idle(operation, draft)
    operation.db.execute(text("""
        UPDATE purchase_setups SET purchase=:purchase, currency=:currency, edits=:edits,
            proposal=CASE WHEN :changed THEN NULL ELSE proposal END,
            active_run=CASE WHEN :keep_preparation THEN active_run ELSE NULL END,
            version=version+1, updated_at=clock_timestamp()
        WHERE id=:id
    """).bindparams(bindparam("edits", type_=JSONB)), values | {
        "id": setup_id, "changed": draft["purchase"] != payload.purchase, "edits": values.get("edits"),
        "keep_preparation": bool(draft["proposal"] and draft["purchase"] == payload.purchase and draft["active_direct"]),
    })
    return idempotent_response(key, owned(operation, setup_id), status=200, version=draft["version"] + 1)


class Preparation(Model):
    language: Literal["en", "es"] = "en"
    direct: bool = False
    confirm_priorities: bool = False
    previous_run: Annotated[UUID, Field(strict=False)] | None = None


@router.post("/{setup_id}/prepare", status_code=202)
def prepare(setup_id: UUID, request: Request, operation: Operation, payload: Preparation | None = None):
    draft = owned(operation, setup_id, lock=True)
    language = payload.language if payload else "en"
    direct = payload.direct if payload else False
    data = {"language": language} if language != "en" else {}
    if direct:
        data["direct"] = True
        if payload.confirm_priorities:
            data["confirm_priorities"] = True
        data["previous_run"] = str(payload.previous_run) if payload.previous_run else None
    key = replay_key(operation, request, data)
    if replay := key.replay():
        return replay
    if draft["case_id"] is None and (not direct or draft["active_run"] == payload.previous_run):
        check_open(draft, request)
        draft = queue(operation, draft, language, direct=direct,
                      confirm_priorities=bool(payload and payload.confirm_priorities))
    return idempotent_response(key, draft, status=202, version=draft["version"])


def active_state(operation, draft):
    if draft["active_run"]:
        return operation.db.execute(text("SELECT state FROM runs WHERE id=:id"),
                                    {"id": draft["active_run"]}).scalar()
    return None


def require_idle(operation, draft):
    if draft["active_direct"] and active_state(operation, draft) in jobs.CANCELLABLE:
        raise HTTPException(409, "This comparison is still being prepared")


def queue(operation, draft, language, *, direct, confirm_priorities=False):
    setup_id = draft["id"]
    if active_state(operation, draft) in jobs.CANCELLABLE:
        return draft
    count = operation.db.execute(text("SELECT count(*) FROM runs WHERE setup_id=:id"), {"id": setup_id}).scalar()
    if count >= 6:
        raise HTTPException(429, "This draft has reached its suggestion limit. You can still enter requirements manually.")
    payload = {"version": draft["version"], "language": language, "direct": direct}
    if confirm_priorities:
        payload["confirm_priorities"] = True
    if direct and draft["active_run"]:
        previous = operation.db.execute(text("""
            SELECT input, error_code FROM runs WHERE id=:id AND setup_id=:setup
        """), {"id": draft["active_run"], "setup": setup_id}).mappings().first()
        if previous and previous["input"]["version"] == draft["version"] and previous["input"]["language"] == language:
            retained = previous["input"].get("retained_run") or str(draft["active_run"])
            if operation.db.execute(text("""
                SELECT 1 FROM provider_calls WHERE run_id IN (:active, :retained)
                    AND state='COMPLETED' AND result IS NOT NULL LIMIT 1
            """), {"active": draft["active_run"], "retained": retained}).scalar():
                payload["retained_run"] = retained
            elif previous["error_code"] == "AI_OUTPUT_INVALID":
                payload["corrective"] = True
    try:
        run = jobs.enqueue(operation.db, case_id=None, setup_id=setup_id, kind="PURCHASE_SETUP",
                           payload=payload, request_id=operation.request_id)
    except jobs.QueueFull:
        raise HTTPException(429, "Processing is busy. Try again later.") from None
    operation.db.execute(text("""
        UPDATE purchase_setups SET active_run=:run, updated_at=clock_timestamp() WHERE id=:id
    """), {"id": setup_id, "run": run})
    return owned(operation, setup_id)


@router.post("/{setup_id}/confirm", status_code=201)
def confirm(setup_id: UUID, payload: ReviewSetup, request: Request, operation: Operation):
    draft = owned(operation, setup_id, lock=True)
    values = payload.model_dump(mode="json", exclude_none=True)
    key = replay_key(operation, request, values)
    if replay := key.replay():
        return replay
    if draft["case_id"] and draft["edits"] == values:
        case = case_row(operation, draft["case_id"])
        return idempotent_response(key, case | {"requirements": requirement_at(operation, case["id"], 1)},
                                   status=201, version=case["version"])
    check_open(draft, request)
    require_idle(operation, draft)
    if not payload.requirements.preferences:
        raise HTTPException(422, "Choose at least one priority before continuing.")
    case_id = create_comparison(operation.db, draft, values, owner_id=operation.owner_id,
                                request_id=operation.request_id)
    return idempotent_response(key, case_row(operation, case_id) | {
        "requirements": requirement_at(operation, case_id, 1),
    }, status=201, version=1)
