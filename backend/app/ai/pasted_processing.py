"""Write pasted results through the fenced source-processing transaction."""

from itertools import batched
from uuid import uuid4

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.budget import meter
from app.ai.evidence import INSTRUCTIONS, TextExcerpt
from app.ai.pasted_quotes import (
    ENGLISH, SPANISH, anchored_passages, context_items, locate_passages, parse_offers, prose_passages,
)
from app.ai.transport import ProviderFailure
from app.domain.duplicates import inherited_facts
from app.ingestion.source_names import source_title
from app.ingestion.sources import append_revision, save_draft
from app.processing.worker import Result, StageFailure


def quotation_details(context, provider, source, schema, passages, language, references, rates):
    if not passages:
        return None, {}, {}
    if not provider:
        return "UNAVAILABLE", {}, {}
    excerpts = []
    copies = {item["label"].casefold() for item in references}
    ignored = [item["evidence"] for item in references + rates]
    for index, (label, offset, end, _) in enumerate(passages[:20]):
        if label and label.casefold() in copies:
            continue
        for start in range(offset, end, 1800):
            excerpt = TextExcerpt(f"offer{index}-{start}", source.id, source.revision,
                                  source.content_hash, source.text_hash, source.text[start:min(start + 2000, end)], start)
            excerpts.append((offset, excerpt))
    status = "PARTIAL" if len(excerpts) > 16 else "COMPLETE"
    details_by_offer, hints_by_offer = {}, {}
    for batch in batched(excerpts[:16], 3):
        try:
            result = meter(context, provider, provider.prepare(
                "quotation_details", schema, [excerpt for _, excerpt in batch], language=language,
            ))
        except ProviderFailure:
            return "PARTIAL", details_by_offer, hints_by_offer
        targets = {excerpt.handle: offset for offset, excerpt in batch}
        for hint in result["field_hints"]:
            fields = hints_by_offer.setdefault(targets[hint["handle"]], {})
            fields.setdefault(hint["field"], set()).add(hint["excerpt"])
        for detail in result["details"]:
            evidence = detail["evidence"]
            if any(evidence["start"] < item["end"] and item["start"] < evidence["end"] for item in ignored):
                continue
            saved = details_by_offer.setdefault(targets[detail["handle"]], [])
            if len(saved) < 16 and not any(
                (item["label"].casefold(), item["value"]) == (detail["label"].casefold(), detail["value"]) for item in saved
            ):
                saved.append({key: value for key, value in detail.items() if key != "handle"})
    return status, details_by_offer, hints_by_offer


def omit_repeated_details(offer):
    represented = {ref for fact in offer["facts"] for ref in fact["evidence_refs"]}
    used = [pointer for pointer in offer["evidence"] if pointer["id"] in represented]
    offer["additional_details"] = [
        detail for detail in offer.get("additional_details", [])
        if not any(detail["value"].casefold() in pointer["excerpt"].casefold()
                   and detail["evidence"]["start"] < pointer["end"]
                   and pointer["start"] < detail["evidence"]["end"] for pointer in used)
    ]


def extract_paste(context, source, schema, provider, *, name_from_content, chunks):
    lease = context.lease
    ui_language = lease.payload.get("language") or "en"
    language = "es" if SPANISH.search(source.text) else "en" if ENGLISH.search(source.text) else ui_language
    rates, references = context_items(source, language)
    passages = anchored_passages(source.text)
    unresolved = 0
    failures = []
    method = "source_text"
    trusted_boundaries = bool(passages)
    if not passages and schema and provider:
        method = "provider"
        excerpts = ([TextExcerpt("paste", source.id, source.revision, source.content_hash, source.text_hash, source.text)]
                    if len(source.text) <= 4400 else [chunk for _, chunk in chunks(source)])
        selected = []
        for excerpt in excerpts[:12]:
            try:
                batch = meter(context, provider, provider.prepare("segment_quotations", schema, [excerpt], language=ui_language))
            except ProviderFailure as failure:
                failures.append(failure.code)
                if failure.uncertain or failure.code in {"AI_BUDGET_EXCEEDED", "PROVIDER_RATE_LIMITED"}:
                    break
            else:
                selected.append((excerpt.start, excerpt.text, batch))
        passages, unresolved = locate_passages(selected)
        unresolved += int(len(excerpts) > 12)
        trusted_boundaries = bool(passages)
    if not passages and schema and not provider and not failures:
        failures.append("AI_NOT_CONFIGURED")
    if not passages and schema:
        passages = prose_passages(source.text)
        if passages:
            method = "source_text_fallback"
            trusted_boundaries = True
            unresolved += int(not failures)
    if not schema:
        failures.append("NO_FIELD_SCHEMA")
    detail_status, details, extra_hints = quotation_details(
        context, provider if schema and not failures else None, source, schema, passages, ui_language, references, rates,
    )
    enriched = []
    for label, start, end, hints in passages:
        combined = {key: {value} for key, value in hints.items()}
        for key, values in extra_hints.get(start, {}).items():
            combined.setdefault(key, set()).update(values)
        enriched.append((label, start, end, {key: next(iter(values)) for key, values in combined.items() if len(values) == 1}))
    offers, fragments = parse_offers(source, schema, language, enriched, rates, references, details_by_offer=details)
    for offer in offers:
        omit_repeated_details(offer)
    unresolved += len(fragments) + max(0, len(passages) - 20)
    if len(offers) == 1 and not lease.payload.get("derive_label"):
        offers[0]["quotation_label"] = source.label
        offers[0]["label_style"] = "plain"
    elif len(offers) == 1 and offers[0]["quotation_label"] in {source.label, "Pasted text", "Untitled quotation"}:
        title = source_title(source.text)
        if title is None and provider and not failures:
            title = name_from_content(context, source, provider, language=ui_language, update_source=False)
        offers[0]["quotation_label"] = title or "Untitled quotation"
        offers[0]["label_style"] = "plain" if title else "untitled"

    # Repeated labels may be distinct source offers. Use the position to keep them separate.
    for reference in references:
        targets = [item for item in offers if item["quotation_label"].casefold() == reference["target"].casefold()]
        reference["resolved"] = len(targets) == 1
    partial = bool(unresolved or failures or any(not value["resolved"] for value in references)
                   or any(item["findings"] or any(fact.get("missing_kind") == "NOT_EXTRACTED" for fact in item["facts"])
                          for item in offers))
    status = ("PARTIAL" if partial else "COMPLETE") if offers else "FAILED"
    batch = {"rates": rates, "duplicate_references": references, "unresolved_count": unresolved,
             "extraction_status": status, "method": method, "unresolved_fragments": fragments,
             "provider_error_code": failures[0] if failures else None, "additional_detail_status": detail_status}
    if not offers:
        code = failures[0] if failures else "AI_NO_PROPOSAL"

        def retain_context(db):
            db.execute(text("""
                UPDATE run_attempts SET output=:output
                WHERE run_id=:run AND generation=:generation AND stage='EXTRACT' AND state='FAILED'
            """).bindparams(bindparam("output", type_=JSONB)), {
                "run": lease.run_id, "generation": lease.generation, "output": {"batch": batch, "extraction_status": status},
            })

        raise StageFailure(code, retryable=code != "AI_BUDGET_EXCEEDED", write=retain_context)

    with context.engine.connect() as db:
        existing = db.execute(text("""
            SELECT p.id, p.ordinal, p.active_revision, d.definition
            FROM proposals p JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=p.active_revision
            WHERE p.source_id=:source AND p.source_revision=:revision AND p.kind='QUOTATION'
                AND p.requirements_number IS NOT DISTINCT FROM :requirements
            ORDER BY p.ordinal, p.id
        """), {"source": source.id, "revision": source.revision,
               "requirements": lease.payload["requirements_number"]}).mappings().all()

    matched = set()
    staged = []
    to_save = []
    to_enrich = []
    references_by_offer = {}
    for offer in offers:
        if INSTRUCTIONS.search(source.text):
            offer["findings"].append({"code": "UNTRUSTED_INSTRUCTIONS",
                                      "detail": "Instructions found in source text were treated as evidence only."})
        offer |= {"coverage_complete": trusted_boundaries, "extraction_status": status}
        start, end = offer["candidate_start"], offer["candidate_end"]
        candidates = []
        for previous in existing:
            saved = previous["definition"]
            if previous["id"] in matched or saved.get("source_duplicate"):
                continue
            if "candidate_start" not in saved and previous["active_revision"] == 1 and saved.get("extraction_status") in {"FAILED", "UNAVAILABLE"}:
                continue
            overlap = max(0, min(end, saved.get("candidate_end", start)) - max(start, saved.get("candidate_start", end)))
            same = saved.get("quotation_label", "").casefold() == offer["quotation_label"].casefold()
            if overlap or same:
                candidates.append(((same, overlap), previous))
        selected = max(candidates, key=lambda match: match[0])[1] if candidates else None
        if selected is None:
            candidate_id = uuid4()
            to_save.append((candidate_id, offer))
        else:
            candidate_id = selected["id"]
            matched.add(candidate_id)
            saved = selected["definition"]
            new_facts = {fact["field"]: (fact["value"], fact.get("missing_kind")) for fact in offer["facts"]}
            old_facts = {fact["field"]: (fact["value"], fact.get("missing_kind")) for fact in saved["facts"]}
            changed = [key for key in new_facts if new_facts[key] != old_facts.get(key)]
            if changed:
                staged.append({"proposal_id": str(candidate_id), "label": offer["quotation_label"],
                               "fields": [fact for fact in offer["facts"] if fact["field"] in changed],
                               "evidence": offer["evidence"]})
            if offer.get("additional_details") and not saved.get("additional_details"):
                to_enrich.append((selected, offer["additional_details"]))
        references_by_offer.setdefault(offer["quotation_label"].casefold(), []).append((candidate_id, offer))
    for item in references:
        choices = references_by_offer.get(item["target"].casefold(), [])
        if len(choices) == 1:
            target_id, original = choices[0]
            item["target_proposal_id"] = str(target_id)
            declaration = item["evidence"]
            saved_copy = next((previous for previous in existing
                               if previous["definition"].get("source_duplicate", {}).get("evidence", {}).get("id")
                               == declaration["id"]), None)
            identity = saved_copy["id"] if saved_copy else uuid4()
            item["proposal_id"] = str(identity)
            if not saved_copy:
                to_save.append((identity, inherited_facts(original, declaration) | {
                    "quotation_label": item["label"], "label_style": "reference" if original["label_style"] == "reference" else "plain",
                    "candidate_start": declaration["start"], "candidate_end": declaration["end"],
                    "coverage_complete": trusted_boundaries, "extraction_status": status, "findings": [],
                    "source_duplicate": {"canonical_proposal_id": str(target_id), "target_label": item["target"],
                                         "evidence": declaration},
                }))
    batch["reconciliation"] = staged

    def store(db):
        for index, (candidate_id, offer) in enumerate(to_save, 1):
            save_draft(db, proposal_id=candidate_id, run_id=lease.run_id, case_id=source.case_id,
                       source_id=source.id, source_revision=source.revision, requirements_number=lease.payload["requirements_number"],
                       definition=offer, actor_id=None, reason="Grounded pasted quotation", ordinal=index)
        for previous, details in to_enrich:
            current = db.execute(text("""
                SELECT p.id,p.active_revision,d.definition,d.actor_id,
                    EXISTS (SELECT 1 FROM quote_revisions q WHERE q.proposal_id=p.id) AS reviewed
                FROM proposals p JOIN proposal_revisions d ON d.proposal_id=p.id AND d.number=p.active_revision
                WHERE p.id=:id AND p.active_revision=:revision AND p.rejected_at IS NULL FOR UPDATE OF p
            """), {"id": previous["id"], "revision": previous["active_revision"]}).mappings().first()
            if current and not current["reviewed"] and current["actor_id"] is None:
                append_revision(db, current, current["definition"] | {"additional_details": details},
                                "Additional quotation details grounded in the saved original", None, lease.run_id)

    first = str(next(iter(references_by_offer.values()))[0][0])
    count = len(offers) + sum("proposal_id" in item for item in references)
    return Result({"result_ref": first, "proposal_count": count, "batch": batch, "extraction_status": status}, write=store)
