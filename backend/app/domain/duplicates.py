"""Repeated source bytes are independent from commercial duplicate decisions."""

from decimal import Decimal
from itertools import combinations

from sqlalchemy import text


def inherited_facts(original: dict, declaration: dict) -> dict:
    evidence = {entry["id"]: entry for entry in original["evidence"]}
    evidence[declaration["id"]] = declaration
    return {"facts": original["facts"], "evidence": list(evidence.values()),
            "additional_details": original.get("additional_details", [])}


def known_values(definition: dict):
    result = {}
    for fact in definition.get("facts", []):
        if fact["status"] == "KNOWN":
            value = fact["value"]
            if isinstance(value, dict) and "amount" in value:
                value = {key: Decimal(part) if key == "amount" else part for key, part in value.items()}
            result[fact["field"]] = value
    return result


def similarities(quotes: list[dict]):
    for first, second in combinations(quotes, 2):
        left, right = (known_values(item["definition"]) for item in (first, second))
        same_source = first.get("source_id") is not None and first.get("source_id") == second.get("source_id")
        shared_bytes = not same_source and first["content_hash"] == second["content_hash"]
        supplier = next((key for key in ("supplier", "supplier_name") if left.get(key)), None)
        reference = next((key for key in ("quotation_reference", "quote_reference") if left.get(key)), None)
        same_commercial_identity = supplier and reference and left.get(supplier) == right.get(supplier) and (
            left.get(reference) == right.get(reference)
        )
        same_facts = len(left) >= 2 and left == right
        if same_commercial_identity or shared_bytes and same_facts:
            source, target = sorted((first, second), key=lambda item: (item.get("confirmed_at") or 0, item["revision_id"]),
                                    reverse=True)
            yield {
                "quote_revision_id": source["revision_id"], "canonical_quote_revision_id": target["revision_id"],
                "reason": "The supplier and quote reference match." if same_commercial_identity
                else "The saved inputs and confirmed details match." if same_facts
                else "The saved inputs match. Check whether these are separate commercial offers.",
            }


def latest_decisions(db, case_id):
    return db.execute(text("""
        SELECT DISTINCT ON (d.quote_revision_id,cr.id)
            d.id, d.quote_revision_id, cr.id AS canonical_quote_revision_id, d.decision, d.reason, d.created_at
        FROM duplicate_decisions d JOIN quotes q ON q.id=d.quote_id AND q.case_id=d.case_id
        JOIN quotes c ON c.id=d.canonical_id AND c.case_id=d.case_id
        JOIN quote_revisions qr ON qr.id=d.quote_revision_id AND qr.number=q.current_revision
        JOIN quote_revisions cr ON cr.quote_id=c.id AND cr.number=c.current_revision
            AND (cr.id=d.canonical_quote_revision_id
                 OR qr.definition->'source_duplicate'->>'canonical_quote_id'=c.id::text)
        WHERE d.case_id=:case
        ORDER BY d.quote_revision_id,cr.id,d.sequence DESC
    """), {"case": case_id}).mappings().all()


def check_edge(records, source, target):
    edges = {item.quote_revision_id: item.canonical_quote_revision_id for item in records if item.decision == "CONFIRM"}
    if source in edges and edges[source] != target:
        raise ValueError("Reject the existing duplicate relation before selecting a different canonical quote")
    seen = {source}
    current = target
    while current is not None:
        if current in seen:
            raise ValueError("Duplicate relations cannot contain cycles")
        seen.add(current)
        current = edges.get(current)
