from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import StringConstraints, model_validator
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.api.common import Idempotency, Operation, etag, idempotent_response, require_version
from app.audit.events import record
from app.domain.rules import Currency, Model, RuleSet

router = APIRouter(prefix="/v1/cases")
TITLE = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]*$")]
DESCRIPTION = Annotated[str, StringConstraints(max_length=4000, pattern=r"^[^\x00]*$")]
REASON = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$")]


class NewCase(Model):
    title: TITLE
    description: DESCRIPTION
    comparison_currency: Currency


class PatchCase(Model):
    title: TITLE | None = None
    description: DESCRIPTION | None = None
    comparison_currency: Currency | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def check_updates(self):
        values = self.model_dump(exclude_unset=True)
        if not values or any(value is None for value in values.values()):
            raise ValueError("Specify at least one valid field to update")
        return self


class PublishRequirements(RuleSet):
    reason: REASON
    resolve_open_requirements: bool = False


class CaseRecord(NewCase):
    id: UUID
    version: int
    requirement_number: int | None
    archived: bool
    created_at: datetime
    updated_at: datetime


class RequirementRecord(RuleSet):
    id: UUID
    number: int
    reason: str
    created_at: datetime


class CaseDetail(CaseRecord):
    requirements: RequirementRecord | None
    requirement_questions: list[str]
    unresolved_requirements: list[str]


class CasePage(Model):
    items: list[CaseRecord]
    next_cursor: UUID | None


CASE_FIELDS = ("id, title, description, comparison_currency, archived, version, "
               "requirement_number, created_at, updated_at")


def case_row(operation: Operation, case_id: UUID, *, for_update: bool = False):
    lock = " FOR UPDATE" if for_update else ""
    row = operation.db.execute(text(f"""
        SELECT {CASE_FIELDS} FROM cases WHERE id = :id AND owner_id = :owner_id{lock}
    """), {"id": case_id, "owner_id": operation.owner_id}).mappings().first()
    if row is None:
        raise HTTPException(404, "Case not found")
    return dict(row)


def requirement_at(operation: Operation, case_id: UUID, number: int):
    row = operation.db.execute(text("""
        SELECT id, number, definition, reason, created_at
        FROM requirement_revisions WHERE case_id = :case_id AND number = :number
    """), {"case_id": case_id, "number": number}).mappings().first()
    if row is None:
        raise HTTPException(404, "Requirement revision not found")
    data = dict(row)
    return data.pop("definition") | data


@router.get("", response_model=CasePage)
def cases(
    operation: Operation, limit: Annotated[int, Query(ge=1, le=100)] = 25, cursor: UUID | None = None,
):
    rows = operation.db.execute(text(f"""
        SELECT {CASE_FIELDS} FROM cases
        WHERE owner_id = :owner_id AND (CAST(:cursor AS uuid) IS NULL OR (created_at, id) < (
            SELECT created_at, id FROM cases WHERE id = :cursor AND owner_id = :owner_id
        ))
        ORDER BY created_at DESC, id DESC LIMIT :length
    """), {"owner_id": operation.owner_id, "cursor": cursor, "length": limit + 1}).mappings().all()
    return {"items": [dict(row) for row in rows[:limit]], "next_cursor": rows[limit - 1].id if len(rows) > limit else None}


@router.post("", status_code=201, response_model=CaseRecord)
def create_case(payload: NewCase, operation: Operation, request: Request):
    values = payload.model_dump()
    replay = Idempotency.from_request(operation, request, values)
    if replay and (previous := replay.replay()):
        return previous
    case_id = uuid4()
    row = operation.db.execute(text(f"""
        INSERT INTO cases (id, owner_id, title, description, comparison_currency)
        VALUES (:id, :owner_id, :title, :description, :comparison_currency)
        RETURNING {CASE_FIELDS}
    """), values | {"id": case_id, "owner_id": operation.owner_id}).mappings().one()
    record(operation.db, "CASE_CREATED", actor_id=operation.owner_id, case_id=case_id,
           resource_id=case_id, request_id=operation.request_id)
    return idempotent_response(replay, dict(row), status=201, version=row.version)


def setup_questions(operation: Operation, case):
    if case["requirement_number"] != 1:
        return [], []
    proposal = operation.db.execute(text("""
        SELECT s.proposal FROM purchase_setups s JOIN runs r ON r.id=s.active_run
        WHERE s.case_id=:case AND s.owner_id=:owner AND r.input->>'direct'='true'
    """), {"case": case["id"], "owner": operation.owner_id}).scalar()
    if not proposal:
        return [], []
    return proposal.get("questions", []), [item["question"] for item in proposal.get("unresolved_mandatory", [])]


def require_resolved_setup(operation: Operation, case):
    if setup_questions(operation, case)[1]:
        raise HTTPException(409, "Clarify the open requirements before comparing or finalizing.")


@router.get("/{case_id}", response_model=CaseDetail, response_model_exclude_none=False)
def get_case(case_id: UUID, operation: Operation, response: Response):
    case = case_row(operation, case_id)
    number = case["requirement_number"]
    response.headers["ETag"] = etag(case["version"])
    questions, unresolved = setup_questions(operation, case)
    return case | {"requirements": requirement_at(operation, case_id, number) if number is not None else None,
                   "requirement_questions": questions, "unresolved_requirements": unresolved}


@router.patch("/{case_id}", response_model=CaseRecord)
def update_case(case_id: UUID, payload: PatchCase, operation: Operation, request: Request):
    case = case_row(operation, case_id, for_update=True)
    values = payload.model_dump(exclude_unset=True)
    replay = Idempotency.from_request(operation, request, values)
    if replay and (previous := replay.replay()):
        return previous
    require_version(request, case["version"])
    data = {key: values.get(key, case[key]) for key in ("title", "description", "comparison_currency", "archived")}
    row = operation.db.execute(text(f"""
        UPDATE cases SET title = :title, description = :description, archived = :archived,
                         comparison_currency = :comparison_currency,
                         version = version + 1, updated_at = now()
        WHERE id = :id RETURNING {CASE_FIELDS}
    """), data | {"id": case_id}).mappings().one()
    metadata = {"version": row.version}
    if row.comparison_currency != case["comparison_currency"]:
        metadata["comparison_currency"] = {"from": case["comparison_currency"], "to": row.comparison_currency}
    record(operation.db, "CASE_UPDATED", actor_id=operation.owner_id, case_id=case_id,
           resource_id=case_id, request_id=operation.request_id, metadata=metadata)
    return idempotent_response(replay, dict(row), status=200, version=row.version)


@router.get("/{case_id}/requirements/{number}", response_model=RequirementRecord, response_model_exclude_none=True)
def get_requirement(case_id: UUID, number: int, operation: Operation):
    case_row(operation, case_id)
    return requirement_at(operation, case_id, number)


@router.post("/{case_id}/requirements", status_code=201, response_model=RequirementRecord)
def publish(case_id: UUID, payload: PublishRequirements, operation: Operation, request: Request):
    case = case_row(operation, case_id, for_update=True)
    values = payload.model_dump(mode="json", exclude_none=True)
    if not payload.resolve_open_requirements:
        values.pop("resolve_open_requirements")
    replay = Idempotency.from_request(operation, request, values)
    if replay and (previous := replay.replay()):
        return previous
    if case["archived"]:
        raise HTTPException(409, "Reopen the case to publish requirements")
    require_version(request, case["version"])
    number = (case["requirement_number"] or 0) + 1
    requirement_id = uuid4()
    reason = values.pop("reason")
    resolves = values.pop("resolve_open_requirements", False)
    if setup_questions(operation, case)[1] and not resolves:
        raise HTTPException(409, "Confirm that you resolved the open requirements before publishing.")
    operation.db.execute(text("""
        INSERT INTO requirement_revisions (id, case_id, number, definition, reason)
        VALUES (:id, :case_id, :number, :definition, :reason)
    """).bindparams(bindparam("definition", type_=JSONB)), {
        "id": requirement_id, "case_id": case_id, "number": number, "definition": values, "reason": reason,
    })
    operation.db.execute(text("""
        UPDATE cases SET requirement_number = :number, version = version + 1, updated_at = now()
        WHERE id = :case_id
    """), {"case_id": case_id, "number": number})
    record(operation.db, "REQUIREMENTS_PUBLISHED", actor_id=operation.owner_id, case_id=case_id,
           resource_id=requirement_id, request_id=operation.request_id, metadata={"revision": number})
    return idempotent_response(replay, requirement_at(operation, case_id, number),
                               status=201, version=case["version"] + 1)
