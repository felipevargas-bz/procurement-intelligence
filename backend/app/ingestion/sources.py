"""Source records and review drafts shared by manual and file processing."""

from hashlib import sha256
import json
from uuid import UUID

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection

from app.domain.rules import FieldDefinition, typed_value

MAX_TEXT_BYTES = 256 * 1024
MAX_FORM_BYTES = 128 * 1024


def append_revision(db, item, definition: dict, reason: str, actor_id: UUID | None, run_id: UUID | None = None):
    number = item.active_revision + 1
    db.execute(text("""
        INSERT INTO proposal_revisions (proposal_id, number, definition, actor_id, reason, review_run_id)
        VALUES (:id, :number, :definition, :actor, :reason, :run)
    """).bindparams(bindparam("definition", type_=JSONB)), {
        "id": item.id, "number": number, "definition": definition, "actor": actor_id, "reason": reason, "run": run_id,
    })
    db.execute(text("UPDATE proposals SET active_revision=:number WHERE id=:id"), {"number": number, "id": item.id})
    return number


def store_manual(db: Connection, *, source: UUID, number: int, content: bytes, media: str, owner: UUID, reason: str):
    digest = sha256(content).hexdigest()
    db.execute(text("""
        INSERT INTO source_revisions (source_id, number, content, content_hash, media_type, size_bytes,
                                      scan_state, actor_id, reason)
        VALUES (:source, :number, :content, :hash, :media, :size, 'NOT_APPLICABLE', :owner, :reason)
    """), {"source": source, "number": number, "content": content, "hash": digest,
           "media": media, "size": len(content), "owner": owner, "reason": reason})
    return digest


def fields_for(db: Connection, case_id: UUID, number: int | None) -> dict[str, FieldDefinition]:
    if number is None:
        return {}
    content = db.execute(text("""
        SELECT definition FROM requirement_revisions WHERE case_id = :case_id AND number = :number
    """), {"case_id": case_id, "number": number}).scalar_one()
    return {entry["key"]: FieldDefinition.model_validate(entry) for entry in content["fields"]}


def validate_form(schema: dict[str, FieldDefinition], supplied: dict):
    if not schema:
        raise ValueError("Publish the case field definitions before capturing a form.")
    for name, value in supplied.items():
        if name not in schema:
            raise ValueError("The form contains an undefined field.")
        if value is not None:
            typed_value(schema[name], value)


def encode_form(values: dict, note: str) -> bytes:
    return json.dumps({"fields": values, "note": note}, ensure_ascii=False, allow_nan=False,
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def draft_facts(schema: dict[str, FieldDefinition], values: dict, actor_id: UUID | None = None):
    facts = []
    for key in schema:
        value = values.get(key)
        if value is None or isinstance(value, str) and not value.strip():
            facts.append({
                "field": key, "status": "UNKNOWN", "value": None,
                "evidence_refs": [], "reason": "No confirmed value was supplied.",
            })
        else:
            facts.append({
                "field": key, "status": "KNOWN", "value": value, "evidence_refs": [],
                "owner_assertion": {"actor_id": str(actor_id), "reason": "Owner supplied this value in the structured form."},
            })
    return facts


def save_draft(
    db: Connection, *, proposal_id: UUID, run_id: UUID, case_id: UUID, source_id: UUID,
    source_revision: int, requirements_number: int | None, definition: dict,
    actor_id: UUID | None, reason: str, ordinal: int = 1, kind: str = "QUOTATION",
):
    db.execute(text("""
        INSERT INTO proposals (id, case_id, source_id, source_revision, requirements_number, run_id, ordinal, active_revision, kind)
        VALUES (:id, :case_id, :source, :source_revision, :requirements, :run_id, :ordinal, 1, :kind)
    """), {"id": proposal_id, "case_id": case_id, "source": source_id, "source_revision": source_revision,
           "requirements": requirements_number, "run_id": run_id, "ordinal": ordinal, "kind": kind})
    db.execute(text("""
        INSERT INTO proposal_revisions (proposal_id, number, definition, actor_id, reason)
        VALUES (:id, 1, :definition, :actor_id, :reason)
    """).bindparams(bindparam("definition", type_=JSONB)), {
        "id": proposal_id, "definition": definition, "actor_id": actor_id, "reason": reason,
    })
