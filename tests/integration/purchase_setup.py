"""Verify the comparison and confirmed requirements share one PostgreSQL transaction."""

import json
from threading import Event
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from fastapi import HTTPException, Response
from starlette.requests import Request

from app.api.dependencies import OwnerOperation
from app.api.analyses import NewAnalysis, freeze
from app.api.cases import PublishRequirements, case_row, get_case, publish
from app.api.setups import Start, confirm, create, owned
from app.api.sources import NewForm, structured
from app.config import database_url
from app.db import connect
from app.domain.rules import Money
from app.domain.setup import ReviewSetup, SetupSuggestion, verify_setup
from app.processing import jobs
from app.processing.setup import setup_plan
from app.processing.worker import Context, advance


def request(path, key, version=None):
    headers = [(b"idempotency-key", key.encode())]
    if version:
        headers.append((b"if-match", f'"{version}"'.encode()))
    return Request({"type": "http", "method": "POST", "path": path, "headers": headers})


engine = connect(database_url())
label = f"Synthetic rollback {uuid4()}"
with engine.begin() as db:
    owner = db.execute(text("SELECT id, username FROM owners")).one()
    operation = OwnerOperation(db, owner.id, owner.username, uuid4())
    draft = json.loads(create(Start(purchase=label, currency="USD"), request("/v1/setups", str(uuid4())), operation).body)

identifier = UUID(draft["id"])
setup = ReviewSetup.model_validate({
    "title": label, "description": label,
    "requirements": {"fields": [{"key": "price", "label": "Price", "type": "money", "report_if_missing": True}],
                     "rules": [], "preferences": [{"field": "normalized_price", "direction": "MINIMIZE"}]},
})
with engine.begin() as db:
    operation = OwnerOperation(db, owner.id, owner.username, uuid4())
    no_priorities = setup.model_copy(update={"requirements": setup.requirements.model_copy(update={"preferences": []})})
    try:
        confirm(identifier, no_priorities, request(f"/v1/setups/{identifier}/confirm", str(uuid4()), version=1), operation)
    except HTTPException as error:
        assert error.status_code == 422 and "Choose at least one priority" in error.detail
    else:
        raise AssertionError("Setup confirmed without an explicit priority")
    assert owned(operation, identifier)["case_id"] is None

submission = request(f"/v1/setups/{identifier}/confirm", str(uuid4()), version=1)
try:
    with engine.begin() as db, patch("app.domain.setup_records.record", side_effect=RuntimeError("Injected audit write failure")):
        confirm(identifier, setup, submission, OwnerOperation(db, owner.id, owner.username, uuid4()))
except RuntimeError as error:
    assert str(error) == "Injected audit write failure"
else:
    raise AssertionError("The injected failure did not run")

with engine.connect() as db:
    assert db.execute(text("SELECT count(*) FROM cases WHERE title=:label"), {"label": label}).scalar_one() == 0
    recovered = owned(OwnerOperation(db, owner.id, owner.username, uuid4()), identifier)
    assert recovered["case_id"] is None and recovered["version"] == 1 and recovered["purchase"] == label

with engine.begin() as db:
    result = json.loads(confirm(identifier, setup, submission, OwnerOperation(db, owner.id, owner.username, uuid4())).body)
    assert result["requirements"]["number"] == 1 and result["requirement_number"] == 1
print("Real PostgreSQL rollback preserved the editable purchase draft; identical retry saved one case and initial revision.")

# Seed the exact checkpoint the worker writes after provider validation. This
# exercises persistence and recovery without making another provider request.
operation_id = uuid4()
statement = "The generator must meet our required operating capacity. The rating and minimum are still unknown."
starter = Start(purchase=statement, currency="USD", operation_id=operation_id, language="en")
submission = request("/v1/setups", str(operation_id))
with engine.begin() as db:
    operation = OwnerOperation(db, owner.id, owner.username, uuid4())
    direct = json.loads(create(starter, submission, operation).body)
    lease = jobs.claim(db, uuid4())
    assert lease and str(lease.run_id) == direct["active_run"]
    suggestion = verify_setup(SetupSuggestion.model_validate({
        "title": "Generator capacity clarification", "description": statement,
        "requirements": setup.requirements.model_dump(mode="json"),
        "grounding": [], "questions": [],
        "unresolved_mandatory": [{
            "excerpt": "must meet our required operating capacity",
            "question": "What minimum capacity, unit and operating rating must the generator meet?",
        }],
    }), statement)
    db.execute(text("""
        INSERT INTO provider_calls (id, run_id, generation, operation, model, prompt_version, schema_version,
            input_fingerprint, state, estimated_input, estimated_output, estimated_microusd, result)
        VALUES (:id, :run, :generation, 'prepare_setup', 'integration-fixture', 'test', 'test',
            :fingerprint, 'COMPLETED', 0, 0, 0, CAST(:result AS jsonb))
    """), {"id": uuid4(), "run": lease.run_id, "generation": lease.generation, "fingerprint": "0" * 64,
           "result": json.dumps(suggestion)})

plan = setup_plan(None)
try:
    with patch("app.processing.setup.create_comparison", side_effect=OperationalError("test", None, RuntimeError())):
        advance(Context(engine, lease), plan, Event())
except OperationalError:
    pass
else:
    raise AssertionError("Expected persistence failure")

with engine.begin() as db:
    operation = OwnerOperation(db, owner.id, owner.username, uuid4())
    assert owned(operation, operation_id)["case_id"] is None
    db.execute(text("UPDATE runs SET lease_expires_at=clock_timestamp() WHERE id=:id"), {"id": lease.run_id})
    resumed = jobs.claim(db, uuid4())
    assert resumed and resumed.run_id == lease.run_id and resumed.generation > lease.generation
advance(Context(engine, resumed), plan, Event())

with engine.begin() as db:
    operation = OwnerOperation(db, owner.id, owner.username, uuid4())
    completed = owned(operation, operation_id)
    case_id = completed["case_id"]
    assert case_id
    for key in (str(operation_id), str(uuid4())):
        replay = json.loads(create(starter, request("/v1/setups", key), operation).body)
        assert replay["case_id"] == str(case_id) and replay["active_run"] == direct["active_run"]
    assert db.execute(text("SELECT count(*) FROM provider_calls WHERE run_id=:id"), {"id": lease.run_id}).scalar_one() == 1
    assert db.execute(text("SELECT count(*) FROM runs WHERE setup_id=:id"), {"id": operation_id}).scalar_one() == 1
    assert db.execute(text("SELECT count(*) FROM requirement_revisions WHERE case_id=:id"), {"id": case_id}).scalar_one() == 1
    visible = get_case(case_id, operation, Response())
    assert visible["unresolved_requirements"] == [suggestion["unresolved_mandatory"][0]["question"]]
    intake_path = f"/v1/cases/{case_id}/sources/form"
    source = structured(case_id, NewForm(label="Synthetic quote", fields={"price": Money(amount="185000", currency="USD")}),
                        request(intake_path, str(uuid4())), operation)
    assert source.status_code == 201
    pending = NewAnalysis(quote_revision_ids=[uuid4()], requirements_revision_id=visible["requirements"]["id"],
                          duplicate_decision_ids=[])
    try:
        freeze(operation, case_row(operation, case_id), pending)
    except HTTPException as error:
        assert error.status_code == 409 and "Clarify the open requirements" in error.detail
    else:
        raise AssertionError("An unresolved mandatory condition permitted evaluation")
    publication = request(f"/v1/cases/{case_id}/requirements", str(uuid4()), version=visible["version"])
    changes = setup.requirements.model_dump(mode="json") | {"reason": "Confirmed no capacity threshold applies"}
    try:
        publish(case_id, PublishRequirements.model_validate(changes), operation, publication)
    except HTTPException as error:
        assert error.status_code == 409
    else:
        raise AssertionError("Publishing skipped the open requirements acknowledgment")
    publish(case_id, PublishRequirements.model_validate(changes | {"resolve_open_requirements": True}), operation, publication)
    assert get_case(case_id, operation, Response())["unresolved_requirements"] == []
print("Direct PostgreSQL creation recovered one retained result after a failed persistence transaction.")
print("Repeated submissions reused one run and requirement revision; ambiguity blocked evaluation until explicitly resolved.")
