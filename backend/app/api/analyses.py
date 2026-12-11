import json
from fractions import Fraction
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import Field, model_validator
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB

from app.ai.extraction import Source
from app.ai.pasted_quotes import ENGLISH, SPANISH, supplied_rates
from app.api.cases import case_row, require_resolved_setup
from app.api.common import Idempotency, Operation, idempotent_response
from app.api.duplicates import current_revision
from app.api.fx import ExternalRate, FIELDS as FX_FIELDS, request_external, surface as fx_surface
from app.api.sources import accepted, ingestion_issues, paste_result, save_provided_rate, verified_document
from app.audit.events import record
from app.domain.comparison import ENGINE_VERSION, price_then_delivery, recommendation_summary
from app.domain.duplicates import latest_decisions
from app.domain.fx import conversion_path, convert
from app.domain.rules import Model, Money, RuleSet
from app.processing import jobs

router = APIRouter(prefix="/v1")
RequestUUID = Annotated[UUID, Field(strict=False)]


class NewAnalysis(Model):
    quote_revision_ids: Annotated[list[RequestUUID], Field(min_length=1, max_length=50)]
    requirements_revision_id: RequestUUID
    fx_snapshot_id: RequestUUID | None = None
    fx_snapshot_ids: Annotated[list[RequestUUID], Field(max_length=3)] = []
    fx_policy: Literal["automatic", "provided", "market"] = "automatic"
    ranking_policy: Literal["price_then_delivery"] | None = None
    duplicate_decision_ids: Annotated[list[RequestUUID], Field(max_length=50)]

    @model_validator(mode="after")
    def unique_inputs(self):
        if any(len(values) != len(set(values)) for values in (self.quote_revision_ids, self.duplicate_decision_ids)):
            raise ValueError("Select each input only once")
        if len(self.fx_snapshot_ids) != len(set(self.fx_snapshot_ids)) or (self.fx_snapshot_id and self.fx_snapshot_ids):
            raise ValueError("Select each exchange-rate snapshot only once")
        return self


def declared_duplicates(db, case_id, quotes):
    copies = {}
    for quote in quotes:
        run = db.execute(text("""
            SELECT r.id FROM proposals p JOIN runs r ON r.id=p.run_id AND r.case_id=p.case_id
            WHERE p.id=:proposal AND p.case_id=:case AND r.kind='MANUAL_CAPTURE'
        """), {"proposal": quote.get("proposal_id"), "case": case_id}).scalar()
        batch = paste_result(db, run) if run else None
        for item in (batch or {}).get("duplicate_references", []):
            if not item["resolved"] or item.get("target_proposal_id") != str(quote.get("proposal_id")):
                continue
            if any(other["source_id"] == quote["source_id"] and
                   other["definition"].get("quotation_label", other["label"]).casefold() == item["label"].casefold()
                   for other in quotes):
                continue
            copies[item["evidence"]["id"]] = item | {
                "source_id": quote["source_id"], "source_revision": quote["source_revision"],
                "canonical_quote_revision_id": quote["revision_id"],
            }
    return list(copies.values())


def rate_for_case(operation, case_id, identity):
    item = operation.db.execute(text(f"""
        SELECT {FX_FIELDS} FROM fx_snapshots WHERE id=:id AND case_id=:case
    """), {"id": identity, "case": case_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Exchange rate not found in this case")
    return fx_surface(item)


def conversion_inputs(manifest):
    currency = manifest["comparison_currency"]
    excluded = {item["quote_revision_id"] for item in manifest["duplicate_decisions"] if item["decision"] == "CONFIRM"}
    quotes = [item for item in manifest["quotes"] if item["revision_id"] not in excluded]
    money = {field["key"] for field in manifest["requirements"]["definition"]["fields"] if field["type"] == "money"}
    currencies = {fact["value"]["currency"] for quote in quotes for fact in quote["definition"]["facts"]
                  if fact["field"] in money and fact["status"] == "KNOWN" and fact["value"]}
    return currencies - {currency}, quotes


def rates_in_source(operation, case_id, source, revision):
    run = operation.db.execute(text("""
            SELECT id, input->>'language' AS language
            FROM runs WHERE case_id=:case AND source_id=:source AND input->>'source_revision'=:revision
              AND kind IN ('MANUAL_CAPTURE','FILE_CAPTURE') AND input->>'manual_paste' IS DISTINCT FROM 'true'
              AND state IN ('SUCCEEDED','WAITING_REVIEW','FAILED')
            ORDER BY created_at DESC,id LIMIT 1
    """), {"case": case_id, "source": source, "revision": str(revision)}).mappings().first()
    batch = paste_result(operation.db, run.id) if run else None
    if batch and batch.get("rates"):
        return batch["rates"]
    item = operation.db.execute(text("""
        SELECT s.id,s.kind,s.label,r.actor_id,r.content,r.content_hash
        FROM sources s JOIN source_revisions r ON r.source_id=s.id AND r.number=:revision
        WHERE s.id=:source AND s.case_id=:case AND s.kind IN ('MANUAL_TEXT','FILE')
    """), {"case": case_id, "source": source, "revision": revision}).mappings().first()
    if not item:
        return []
    if item.kind == "FILE":
        artifact = verified_document(operation, item.id, revision)
        if not artifact:
            return []
        original, digest = artifact.normalized_text, artifact.text_hash
    else:
        original, digest = item.content, item.content_hash
    if original is None or sha256(original).hexdigest() != digest:
        return []
    value = original.decode("utf-8")
    snapshot = Source(item.id, revision, case_id, item.kind, item.label, item.actor_id, item.content_hash,
                      value, digest, [])
    spanish, english = bool(SPANISH.search(value)), bool(ENGLISH.search(value))
    languages = ["es"] if spanish and not english else ["en"] if english and not spanish else (
        [run.language] if run and run.language in {"es", "en"} else ["es", "en"]
    )
    return [rate for language in languages for rate in supplied_rates(snapshot, language)]


def supplied_rate(operation, case_id, quotes, pair, currency):
    matches = {}
    sources = sorted({(quote["source_id"], quote["source_revision"]) for quote in quotes})
    for source, revision in sources:
        for rate in rates_in_source(operation, case_id, source, revision):
            if {rate["base_currency"], rate["quote_currency"]} != pair:
                continue
            value = Fraction(rate["rate"])
            normalized = value if rate["quote_currency"] == currency else 1 / value
            matches.setdefault((normalized, rate["fictional"]), (source, revision, rate))
    return next(iter(matches.values())) if len(matches) == 1 else None


PROVIDERS = (("ECB", "EUR", "USD"), ("TRM", "USD", "COP"))


def resolve_rate(operation, case_id, request, manifest, policy):
    currencies, quotes = conversion_inputs(manifest)
    rates = manifest["fx_snapshots"]
    currency = manifest["comparison_currency"]

    def covered(options):
        return all(conversion_path(source, currency, options) is not None for source in currencies)

    def pair_of(rate):
        return frozenset((rate["base_currency"], rate["quote_currency"]))

    def save_basis():
        used = {step["id"] for source in currencies for step, _ in conversion_path(source, currency, rates)}
        manifest["fx_snapshots"] = [rate for rate in rates if rate["id"] in used]
        manifest["fx_snapshot"] = manifest["fx_snapshots"][0] if used else None
        derived = []
        for source in sorted(currencies):
            if len(conversion_path(source, currency, rates)) > 1:
                try:
                    result = convert(Money(amount="1", currency=source), currency, rates)
                except ValueError:
                    raise HTTPException(422, "The derived exchange rate exceeds the supported range.") from None
                derived.append({"base_currency": source, "quote_currency": currency,
                                "rate": result.unrounded, "rate_ids": result.rate_ids})
        manifest["fx_cross_rates"] = derived

    if not currencies:
        save_basis()
        return None
    pairs = {pair_of(rate) for rate in rates}
    if len(pairs) != len(rates):
        raise HTTPException(409, "Select only one exchange rate per currency pair.")
    if policy == "market" and any(rate["mode"] != "EXTERNAL" for rate in rates):
        raise HTTPException(409, "Use only official rates in market mode.")
    if policy == "provided" and any(rate["mode"] == "EXTERNAL" for rate in rates):
        raise HTTPException(409, "Use only supplied rates in exercise mode.")
    if covered(rates):
        save_basis()
        return None
    if policy != "market":
        source_pairs = [frozenset((source, currency)) for source in sorted(currencies)]
        source_pairs.extend(frozenset((base, quote)) for _, base, quote in PROVIDERS)
        for pair in source_pairs:
            if pair in pairs:
                continue
            supplied = supplied_rate(operation, case_id, quotes, pair, currency if currency in pair else "USD")
            if supplied:
                identity = save_provided_rate(operation, request, case_id, *supplied)
                rates.append(jsonable_encoder(rate_for_case(operation, case_id, identity)))
                pairs.add(pair)
                if covered(rates):
                    save_basis()
                    return None
    if policy == "provided" or any(
        rate["mode"] == "PROVIDED" and any(word in rate["source_note"].casefold()
                                          for word in ("fictional", "ficticia", "ficticio", "illustrative"))
        for rate in rates
    ):
        raise HTTPException(409, "Supply an exchange rate that connects the missing currencies.")
    options = [{"provider": provider, "base_currency": base, "quote_currency": quote}
               for provider, base, quote in PROVIDERS if frozenset((base, quote)) not in pairs]
    paths = [conversion_path(source, currency, rates + options) for source in sorted(currencies)]
    if any(path is None for path in paths):
        raise HTTPException(409, "Supply an exchange rate that connects the missing currencies.")
    for path in paths:
        for rate, _ in path:
            if "provider" in rate:
                values = ExternalRate(mode="EXTERNAL", **rate)
                return request_external(operation, case_id, request, values.model_dump(), reuse_pending=True)


def freeze(operation, case, payload):
    require_resolved_setup(operation, case)
    db = operation.db
    case_id = case["id"]
    requirements = db.execute(text("""
        SELECT id, number, definition, reason, created_at FROM requirement_revisions
        WHERE id=:id AND case_id=:case
    """), {"id": payload.requirements_revision_id, "case": case_id}).mappings().first()
    if requirements is None:
        raise HTTPException(404, "Requirement revision not found")
    if requirements.number != case["requirement_number"]:
        raise HTTPException(412, "Select the current requirement revision")
    rate_ids = [payload.fx_snapshot_id] if payload.fx_snapshot_id else payload.fx_snapshot_ids
    rates = [rate_for_case(operation, case_id, identity) for identity in sorted(rate_ids)]

    revisions = sorted(payload.quote_revision_ids)
    rows = []
    for identity in revisions:
        current = current_revision(operation, case_id, identity)
        if current.number != current.current_revision:
            raise HTTPException(412, "Select only current confirmed quotation revisions")
        row = db.execute(text("""
            SELECT q.id, r.id AS revision_id, r.number, r.definition, r.confirmed_at,
                   r.requirements_number, s.id AS source_id, s.label AS label, p.source_revision, p.id AS proposal_id
            FROM quote_revisions r JOIN quotes q ON q.id=r.quote_id
            JOIN proposals p ON p.id=r.proposal_id AND p.case_id=q.case_id
            JOIN sources s ON s.id=p.source_id AND s.case_id=q.case_id
            WHERE q.case_id=:case AND r.id=:id
        """), {"case": case_id, "id": identity}).mappings().one()
        rows.append(dict(row))
    selected = set(revisions)
    choices = {item.id: dict(item) for item in latest_decisions(db, case_id)
               if item.quote_revision_id in selected and item.canonical_quote_revision_id in selected}
    required = {identity for identity, item in choices.items() if item["decision"] == "CONFIRM"}
    picked = set(payload.duplicate_decision_ids)
    if picked - choices.keys():
        raise HTTPException(412, "Select current duplicate decisions for the selected quotations")
    if required - picked:
        raise HTTPException(409, "Include all confirmed duplicate decisions for the selected quotations")
    missing_canonical = any(
        item.decision == "CONFIRM" and item.quote_revision_id in selected and item.canonical_quote_revision_id not in selected
        for item in latest_decisions(db, case_id)
    )
    if missing_canonical:
        raise HTTPException(409, "Include the canonical quotation for every selected duplicate")
    manifest = {
        "case_id": case_id, "case_title": case["title"], "case_description": case["description"],
        "comparison_currency": case["comparison_currency"],
        "requirements": dict(requirements), "quotes": rows, "fx_snapshot": None, "fx_snapshots": rates,
        "duplicate_decisions": [choices[identity] for identity in sorted(picked)], "engine_version": ENGINE_VERSION,
        "declared_duplicates": declared_duplicates(db, case_id, rows),
        "ingestion_issues": ingestion_issues(db, case_id),
    }
    if payload.ranking_policy:
        rules = RuleSet.model_validate(requirements.definition)
        try:
            preferences = price_then_delivery({field.key: field for field in rules.fields})
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        manifest["ranking_policy"] = payload.ranking_policy
        manifest["ranking_preferences"] = [item.model_dump(mode="json") for item in preferences]
    return jsonable_encoder(manifest)


@router.post("/cases/{case_id}/analyses", status_code=202)
def add(case_id: UUID, payload: NewAnalysis, operation: Operation, request: Request):
    case = case_row(operation, case_id, for_update=True)
    values = payload.model_dump(mode="json")
    if payload.ranking_policy is None:
        values.pop("ranking_policy")
    for key in ("quote_revision_ids", "duplicate_decision_ids", "fx_snapshot_ids"):
        values[key].sort()
    replay = Idempotency.from_request(operation, request, values)
    if replay and (saved := replay.replay()):
        return saved
    if case["archived"]:
        raise HTTPException(409, "Reopen the case to compare quotations")
    manifest = freeze(operation, case, payload)
    rate_run = resolve_rate(operation, case_id, request, manifest, payload.fx_policy)
    if rate_run:
        return idempotent_response(replay, {"state": "RATE_PENDING", "run_id": rate_run,
                                            "fx_snapshot_ids": [rate["id"] for rate in manifest["fx_snapshots"]]}, status=202)
    if len(json.dumps(manifest, separators=(",", ":")).encode()) > 2 * 1024 * 1024:
        raise HTTPException(413, "Select fewer quotations to keep the report within size limits")
    identifier = uuid4()
    try:
        run_id = jobs.enqueue(operation.db, kind="ANALYSIS", case_id=case_id,
                              payload={"analysis_id": str(identifier)}, request_id=operation.request_id)
    except jobs.QueueFull:
        raise HTTPException(429, "The processing queue is full") from None
    operation.db.execute(text("""
        INSERT INTO analyses (id, case_id, run_id, owner_id, engine_version, input_hash, manifest)
        VALUES (:id, :case, :run, :owner, :version, :hash, :manifest)
    """).bindparams(bindparam("manifest", type_=JSONB)), {
        "id": identifier, "case": case_id, "run": run_id, "owner": operation.owner_id,
        "version": ENGINE_VERSION, "hash": jobs.fingerprint(manifest), "manifest": manifest,
    })
    record(operation.db, "ANALYSIS_REQUESTED", actor_id=operation.owner_id, case_id=case_id, resource_id=identifier,
           run_id=run_id, request_id=operation.request_id)
    return idempotent_response(replay, accepted(identifier, run_id), status=202)


def analysis(operation, identity):
    item = operation.db.execute(text("""
        SELECT a.id, a.case_id, a.run_id, a.created_at, a.input_hash, a.engine_version, a.manifest,
               t.result, t.result_hash, c.requirement_number, c.comparison_currency, c.archived, r.state, r.error_code
        FROM analyses a JOIN cases c ON c.id=a.case_id AND c.owner_id=:owner
        JOIN runs r ON r.id=a.run_id AND r.case_id=a.case_id
        LEFT JOIN analysis_results t ON t.analysis_id=a.id
        WHERE a.id=:id
    """), {"id": identity, "owner": operation.owner_id}).mappings().first()
    if item is None:
        raise HTTPException(404, "Analysis not found")
    return item


def is_outdated(operation, item):
    manifest = item.manifest
    if item.requirement_number != manifest["requirements"]["number"] or item.comparison_currency != manifest["comparison_currency"]:
        return True
    if "ingestion_issues" in manifest and manifest["ingestion_issues"] != ingestion_issues(operation.db, item.case_id):
        return True
    revisions = {UUID(record["revision_id"]) for record in manifest["quotes"]}
    current = operation.db.execute(text("""
        SELECT r.id FROM quote_revisions r JOIN quotes q ON q.id=r.quote_id AND q.current_revision=r.number
        WHERE q.case_id=:case AND r.id = ANY(CAST(:selected AS uuid[]))
    """), {"case": item.case_id, "selected": list(revisions)}).scalars().all()
    if set(current) != revisions:
        return True
    previous = {UUID(decision["id"]) for decision in manifest["duplicate_decisions"] if decision["decision"] == "CONFIRM"}
    active = {decision.id for decision in latest_decisions(operation.db, item.case_id)
              if decision.decision == "CONFIRM" and decision.quote_revision_id in revisions}
    return previous != active


@router.get("/analyses/{analysis_id}")
def detail(analysis_id: UUID, operation: Operation):
    item = analysis(operation, analysis_id)
    summary = {key: item[key] for key in ("id", "case_id", "run_id", "created_at", "input_hash",
                                          "engine_version", "state", "error_code", "result", "result_hash")}
    return summary | {
        "recommendation": recommendation_summary(item.result, item.manifest),
        "outdated": is_outdated(operation, item), "fx_snapshot": item.manifest["fx_snapshot"],
        "fx_snapshots": item.manifest.get("fx_snapshots") or ([item.manifest["fx_snapshot"]] if item.manifest["fx_snapshot"] else []),
        "fx_cross_rates": item.manifest.get("fx_cross_rates", []),
        "requirements_revision": item.manifest["requirements"]["number"],
        "declared_duplicates": item.manifest.get("declared_duplicates") if "declared_duplicates" in item.manifest
        else declared_duplicates(operation.db, item.case_id, item.manifest["quotes"]),
        "fields": item.manifest["requirements"]["definition"]["fields"],
        "quote_details": {row["revision_id"]: row["definition"]["additional_details"] for row in item.manifest["quotes"]
                          if row["definition"].get("additional_details")},
        "quote_sources": {row["revision_id"]: {"id": row["source_id"], "revision": row.get("source_revision"), "proposal": row.get("proposal_id")}
                          for row in item.manifest["quotes"]},
    }


@router.get("/cases/{case_id}/analyses")
def list_analyses(case_id: UUID, operation: Operation):
    case_row(operation, case_id)
    rows = operation.db.execute(text("""
        SELECT a.id, a.run_id, a.created_at, r.state, a.engine_version
        FROM analyses a JOIN runs r ON r.id=a.run_id AND r.case_id=a.case_id
        WHERE a.case_id=:case ORDER BY a.created_at DESC, a.id DESC LIMIT 100
    """), {"case": case_id}).mappings().all()
    return {"items": [dict(item) for item in rows]}
