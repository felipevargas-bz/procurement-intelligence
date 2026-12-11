"""Chunked source extraction and explicit reconciliation of competing readings."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import text

from app.ai.budget import meter
from app.ai.pasted_processing import extract_paste
from app.ai.evidence import ImagePage, INSTRUCTIONS, TextExcerpt
from app.ai.transport import Provider, ProviderFailure
from app.domain.rules import Capacity, Money, typed_value
from app.ingestion.source_names import source_title
from app.ingestion.sources import draft_facts, fields_for, save_draft
from app.processing import jobs, spool
from app.processing.worker import Context, Result, StageFailure

CHUNK = 1600
OVERLAP = 120


@dataclass(frozen=True)
class Source:
    id: UUID
    revision: int
    case_id: UUID
    kind: str
    label: str
    actor: UUID
    content_hash: str
    text: str
    text_hash: str
    pages: list[dict]


def load_source(context: Context, previous: dict) -> Source:
    lease = context.lease
    revision = lease.payload["source_revision"]
    with context.engine.connect() as db:
        snapshot = db.execute(text("""
            SELECT s.id, s.kind, s.label, r.actor_id, r.content, r.content_hash, r.scan_state
            FROM sources s JOIN source_revisions r ON r.source_id = s.id AND r.number = :revision
            WHERE s.id = :source AND s.case_id = :case
        """), {"source": lease.source_id, "case": lease.case_id, "revision": revision}).mappings().first()
        if snapshot is None:
            raise StageFailure("ARTIFACT_MISSING")
        if snapshot.kind == "FILE":
            if snapshot.scan_state != "CLEAN":
                raise StageFailure("SCAN_REQUIRED", retryable=True)
            artifact = previous.get("PARSE_OCR", {}).get("artifact_id")
            if not artifact:
                raise StageFailure("ARTIFACT_MISSING")
            result = db.execute(text("""
                SELECT normalized_text, text_hash, pages FROM document_artifacts
                WHERE id = :id AND run_id = :run AND source_id = :source
                  AND source_revision = :revision AND input_hash = :hash
            """), {"id": UUID(artifact), "run": lease.run_id, "source": lease.source_id,
                   "revision": revision, "hash": snapshot.content_hash}).mappings().first()
            if result is None:
                raise StageFailure("ARTIFACT_MISSING")
            original, digest, pages = result.normalized_text, result.text_hash, result.pages
        else:
            original, digest = snapshot.content, snapshot.content_hash
            pages = []
    if sha256(original).hexdigest() != digest:
        raise StageFailure("ARTIFACT_INVALID")
    text_value = original.decode("utf-8")
    return Source(snapshot.id, revision, lease.case_id, snapshot.kind, snapshot.label, snapshot.actor_id,
                  snapshot.content_hash, text_value, digest, pages)


def chunks(source: Source):
    pages = source.pages or [{"page": None, "start": 0, "end": len(source.text), "method": "TEXT"}]
    index = 0
    for page in pages:
        start, end = page["start"], page["end"]
        while start < end:
            index += 1
            stop = min(start + CHUNK, end)
            yield page, TextExcerpt(
                f"chunk{index}", source.id, source.revision, source.content_hash,
                source.text_hash, source.text[start:stop], start,
            )
            if stop == end:
                break
            start = stop - OVERLAP


def call(context, provider, operation, schema, texts, images=None, *, language="en"):
    try:
        return meter(context, provider, provider.prepare(operation, schema, texts, images=images, language=language))
    except ProviderFailure as error:
        if error.code != "AI_OUTPUT_INVALID":
            raise
    return meter(context, provider, provider.prepare(operation, schema, texts, images=images, corrective=True, language=language))


def read_page(source: Source, page: dict) -> ImagePage:
    raster = page["raster"]
    if raster is None:
        raise ProviderFailure("AI_IMAGE_INVALID")
    try:
        path = spool.derivative_path(UUID(raster["storage_key"]))
        with spool.directory(path.parent) as folder:
            data = spool.bounded_read(folder, path.name, spool.MAX_RASTER)
        if len(data) != raster["bytes"] or sha256(data).hexdigest() != raster["sha256"]:
            raise ValueError
    except (OSError, KeyError, ValueError, StageFailure):
        raise ProviderFailure("AI_IMAGE_INVALID") from None
    return ImagePage(f'page{page["page"]}', source.id, source.revision, source.content_hash,
                     page["page"], raster["sha256"], data)


def reconcile(schema, candidates: list[tuple[str, dict]]):
    proposals = {}
    for method, candidate in candidates:
        key = candidate["quotation_label"].strip().casefold()
        target = proposals.setdefault(key, {
            "quotation_label": candidate["quotation_label"], "evidence": {}, "facts": {},
            "findings": [], "additional_details": {},
        })
        for detail in candidate.get("additional_details", []):
            identity = (detail["label"].casefold(), detail["value"])
            if len(target["additional_details"]) < 16:
                target["additional_details"].setdefault(identity, detail)
        evidence_ids = {}
        for evidence in candidate["evidence"]:
            original_id = evidence["id"]
            identity = sha256(json.dumps(
                {name: value for name, value in evidence.items() if name != "id"}, sort_keys=True,
            ).encode()).hexdigest()
            evidence_ids[original_id] = identity
            target["evidence"][identity] = evidence | {"id": identity}
        for fact in candidate["facts"]:
            readings = target["facts"].setdefault(fact["field"], [])
            if fact["status"] != "KNOWN":
                continue
            value = typed_value(schema[fact["field"]], fact["value"])
            if isinstance(value, Money):
                value = (Decimal(value.amount), value.currency)
            elif isinstance(value, Capacity):
                value = (Decimal(value.amount), value.unit, value.rating)
            match = next((row for row in readings if row["typed"] == value), None)
            refs = {evidence_ids[item] for item in fact["evidence_refs"]}
            if match is None:
                readings.append({"value": fact["value"], "typed": value, "method": method, "refs": refs})
            else:
                match["refs"].update(refs)
    results = []
    for proposal in proposals.values():
        used = set()
        facts = []
        for field in schema:
            readings = proposal["facts"].get(field, [])
            if not readings:
                facts.append({"field": field, "status": "UNKNOWN", "value": None, "evidence_refs": [],
                              "reason": "No supported value was extracted."})
            elif len(readings) == 1:
                best = readings[0]
                refs = sorted(best["refs"])[:12]
                used.update(refs)
                facts.append({"field": field, "status": "KNOWN", "value": best["value"],
                              "evidence_refs": refs, "reason": None})
            else:
                alternatives = []
                for reading in readings[:6]:
                    refs = sorted(reading["refs"])[:4]
                    used.update(refs)
                    alternatives.append({"value": reading["value"], "method": reading["method"], "evidence_refs": refs})
                facts.append({"field": field, "status": "CONFLICT", "value": None,
                              "evidence_refs": [], "reason": "The source readings disagree.", "alternatives": alternatives})
                proposal["findings"].append({"code": "EVIDENCE_CONFLICT", "field": field,
                                             "detail": "Review the competing readings before confirming this field."})
        results.append({
            "quotation_label": proposal["quotation_label"], "facts": facts, "findings": proposal["findings"],
            "evidence": [proposal["evidence"][key] for key in sorted(used)],
            "additional_details": list(proposal["additional_details"].values()),
        })
    return results


def name_from_content(context: Context, source: Source, provider: Provider | None, *, language="en", update_source=True):
    if not context.lease.payload.get("derive_label"):
        return None
    title = source_title(source.text)
    if title or provider is None or not source.text.strip():
        return title
    # Include the signature without sending an entire attachment for its name.
    offsets = [0]
    if len(source.text) > CHUNK:
        offsets.append(max(CHUNK, len(source.text) - CHUNK))
    excerpts = [
        TextExcerpt(f"name{index}", source.id, source.revision, source.content_hash, source.text_hash,
                    source.text[start:start + CHUNK], start)
        for index, start in enumerate(offsets)
    ]
    try:
        result = meter(context, provider, provider.prepare("name_quotation", {}, excerpts, language=language))
    except ProviderFailure:
        return None
    name = result["label"]
    if update_source and name and name != source.label:
        with context.engine.begin() as db:
            jobs.require_lease(db, context.lease)
            db.execute(text("""
                UPDATE sources SET label=:name
                WHERE id=:id AND case_id=:case AND current_revision=:revision
            """), {"name": name, "id": source.id, "case": source.case_id, "revision": source.revision})
    return name


def process(context: Context, previous: dict, *, provider: Provider | None):
    source = load_source(context, previous)
    manual = source.kind == "FORM"
    if manual:
        provider = None
    with context.engine.connect() as db:
        schema = fields_for(db, source.case_id, context.lease.payload["requirements_number"])
    if source.kind == "MANUAL_TEXT" and context.lease.payload.get("paste_batch"):
        return extract_paste(context, source, schema, provider, name_from_content=name_from_content, chunks=chunks)
    language = context.lease.payload.get("language") or "en"
    name = name_from_content(context, source, provider, language=language)
    candidates = []
    coverage = {"chunks": [], "pages": []}
    findings = []
    if not provider and not manual:
        findings.append({"code": "AI_NOT_CONFIGURED", "detail": "Automated extraction is unavailable. Review manually."})
    elif not schema:
        findings.append({"code": "NO_FIELD_SCHEMA", "detail": "Publish a field schema before asking the provider to extract facts."})
    if INSTRUCTIONS.search(source.text):
        findings.append({"code": "UNTRUSTED_INSTRUCTIONS", "detail": "Instructions found in source text were treated as evidence only."})
    blocked = None
    for page, chunk in chunks(source):
        entry = {"handle": chunk.handle, "page": page["page"], "start": chunk.start, "end": chunk.start + len(chunk.text)}
        reason = blocked or ("AI_NOT_CONFIGURED" if not provider else "NO_FIELD_SCHEMA" if not schema else None)
        if reason or not chunk.text.strip():
            coverage["chunks"].append(entry | {"state": "OMITTED", "code": reason or "EMPTY_TEXT"})
            continue
        try:
            batch = call(context, provider, "extract", schema, [chunk], language=language)
        except ProviderFailure as failure:
            coverage["chunks"].append(entry | {"state": "FAILED", "code": failure.code})
            if failure.uncertain or failure.code in {"AI_BUDGET_EXCEEDED", "PROVIDER_RATE_LIMITED", "PROVIDER_UNAVAILABLE"}:
                blocked = failure.code
        else:
            method = {"OCR": "OCR", "NATIVE": "NATIVE_TEXT"}.get(page["method"], "MODEL")
            candidates.extend((method, item) for item in batch)
            coverage["chunks"].append(entry | {"state": "EXTRACTED" if batch else "FAILED",
                                               **({} if batch else {"code": "AI_NO_PROPOSAL"})})
    count = 0
    conflict = any(fact["status"] == "CONFLICT" for item in reconcile(schema, candidates) for fact in item["facts"])
    for page in source.pages:
        entry = {"page": page["page"], "extraction": page["method"]}
        if not page["raster"] or page["method"] not in {"OCR", "UNREADABLE"} and not conflict:
            coverage["pages"].append(entry | {"state": "NOT_NEEDED"})
            continue
        reason = blocked or ("AI_VISION_UNAVAILABLE" if not provider or not provider.settings.vision_model else None)
        if not schema or reason or count >= provider.settings.max_vision_calls:
            coverage["pages"].append(entry | {"state": "OMITTED", "code": reason or "VISION_SELECTION_LIMIT"})
            continue
        count += 1
        try:
            image = read_page(source, page)
            batch = call(context, provider, "interpret_pages", schema, [], [image], language=language)
        except ProviderFailure as failure:
            coverage["pages"].append(entry | {"state": "FAILED", "code": failure.code})
            if failure.uncertain or failure.code in {"AI_BUDGET_EXCEEDED", "PROVIDER_RATE_LIMITED"}:
                blocked = failure.code
        else:
            candidates.extend(("VISION", item) for item in batch)
            coverage["pages"].append(entry | {"state": "EXTRACTED" if batch else "FAILED",
                                              **({} if batch else {"code": "AI_NO_PROPOSAL"})})

    complete = bool(provider and schema and (coverage["chunks"] or coverage["pages"])) and all(
        item["state"] in {"EXTRACTED", "NOT_NEEDED"} for items in coverage.values() for item in items
    )
    if not complete and not manual:
        findings.append({"code": "PARTIAL_COVERAGE", "detail": "Some source content was not analyzed automatically."})
    if blocked == "PROVIDER_OUTCOME_UNKNOWN":
        findings.append({"code": blocked, "detail": "A request timed out and may have incurred a provider charge."})
    if blocked == "PROVIDER_TEMPORARILY_UNAVAILABLE":
        findings.append({"code": blocked, "detail": "The AI provider is temporarily unavailable. Try again later."})
    if blocked == "PROVIDER_RATE_LIMITED":
        findings.append({"code": blocked, "detail": "The provider limited requests. Review manually or wait for quota to recover."})
    lease = context.lease
    output = reconcile(schema, candidates)
    if name and len(output) == 1:
        output[0]["quotation_label"] = name
    if not output:
        values = json.loads(source.text)["fields"] if source.kind == "FORM" else {}
        output = [{"quotation_label": name or source.label, "facts": draft_facts(schema, values, source.actor),
                   "evidence": [], "findings": []}]

    if len(output) > 20:
        complete = False
        findings.append({"code": "PROPOSAL_LIMIT", "detail": "Only the first twenty proposals were stored. Review the remaining source content separately."})
    extraction_status = ("MANUAL" if manual else "COMPLETE" if complete else "PARTIAL" if candidates
                         else "UNAVAILABLE" if not provider else "FAILED")
    for proposal in output:
        for fact in proposal["facts"]:
            if fact["status"] == "UNKNOWN":
                fact["missing_kind"] = "NOT_PROVIDED" if complete or manual else (
                    "UNREADABLE" if source.pages and all(page["method"] == "UNREADABLE" for page in source.pages)
                    else "NOT_EXTRACTED"
                )
                if fact["missing_kind"] == "NOT_EXTRACTED":
                    fact["reason"] = "Automated review has not established this value. Check the saved source."
    batches = [(uuid4(), proposal | {
        "findings": proposal["findings"] + findings, "coverage_complete": complete or manual, "coverage": coverage,
        "extraction_status": extraction_status,
    }) for proposal in output[:20]]

    def store(db):
        for ordinal, (proposal_id, proposal) in enumerate(batches, 1):
            save_draft(db, proposal_id=proposal_id, run_id=lease.run_id, case_id=source.case_id,
                       source_id=source.id, source_revision=source.revision,
                       requirements_number=lease.payload["requirements_number"], definition=proposal,
                       actor_id=source.actor if source.kind == "FORM" else None,
                       reason="Reviewable source extraction", ordinal=ordinal)

    return Result({"result_ref": str(batches[0][0]), "proposal_count": len(batches),
                   "coverage_complete": complete or manual, "extraction_status": extraction_status},
                  write=store, state="SUCCEEDED" if complete else "SKIPPED")
