from sqlalchemy import text

from app.domain.rules import typed_value


def acknowledgement(finding: dict) -> str:
    return finding["code"] + (":" + finding["field"] if finding.get("field") else "")


def manual_changes(definition: dict, schema: dict, changes: dict, owner_id, reason: str):
    known = {fact["field"]: fact for fact in definition["facts"]}
    if any(key not in schema for key in changes):
        raise ValueError("An edited field does not belong to this case schema")
    for key, new in changes.items():
        old = known.get(key, {})
        if new is not None:
            typed_value(schema[key], new)
            if isinstance(new, str) and not new.strip():
                raise ValueError("Use an explicit unknown for a blank value")
        known[key] = {
            "field": key, "status": "UNKNOWN" if new is None else "KNOWN", "value": new,
            "reason": reason if new is None else None, "evidence_refs": [],
            "owner_assertion": {"actor_id": str(owner_id), "reason": reason, "previous_value": old.get("value"),
                                "previous_evidence_refs": old.get("evidence_refs") or
                                old.get("owner_assertion", {}).get("previous_evidence_refs", [])},
        }
    findings = [item for item in definition.get("findings", [])
                if not (item.get("code") == "EVIDENCE_CONFLICT" and item.get("field") in changes)]
    return definition | {"facts": [known[key] for key in schema if key in known], "findings": findings}


def referenced_evidence(facts):
    result = set()
    for fact in facts:
        result.update(fact.get("evidence_refs", []))
        for alternative in fact.get("alternatives", []):
            result.update(alternative.get("evidence_refs", []))
    return result


def verify_evidence(db, case_id, evidence: dict):
    original = db.execute(text("""
        SELECT r.content, r.scan_state
        FROM sources s JOIN source_revisions r ON r.source_id=s.id
        WHERE s.case_id=:case AND s.id=:source AND r.number=:revision AND r.content_hash=:hash
    """), {"case": case_id, "source": evidence["source_id"], "revision": evidence["source_revision"],
           "hash": evidence["source_hash"]}).mappings().first()
    if original is None:
        return False
    if evidence["kind"] == "TEXT_RANGE":
        digest = evidence["text_artifact_hash"]
        if original.content is not None and digest == evidence["source_hash"]:
            content = original.content
        elif original.scan_state == "CLEAN":
            content = db.execute(text("""
                SELECT normalized_text FROM document_artifacts
                WHERE source_id=:source AND source_revision=:revision AND input_hash=:hash AND text_hash=:digest
                ORDER BY created_at DESC LIMIT 1
            """), {"source": evidence["source_id"], "revision": evidence["source_revision"],
                   "hash": evidence["source_hash"], "digest": digest}).scalar()
        else:
            return False
        if content is None:
            return False
        text_value = content.decode("utf-8")
        return 0 <= evidence["start"] < evidence["end"] <= len(text_value) and (
            text_value[evidence["start"]:evidence["end"]] == evidence["excerpt"]
        )
    if evidence["kind"] == "PAGE_REGION" and original.scan_state == "CLEAN":
        return db.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM document_artifacts a, jsonb_array_elements(a.pages) p
                WHERE a.source_id=:source AND a.source_revision=:revision AND a.input_hash=:hash
                  AND (p->>'page')::int=:page AND p->'raster'->>'sha256'=:digest
            )
        """), {"source": evidence["source_id"], "revision": evidence["source_revision"],
               "hash": evidence["source_hash"], "page": evidence["page"], "digest": evidence["derivative_hash"]}).scalar()
    return False
