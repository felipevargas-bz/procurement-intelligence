"""Reproducible technical and commercial comparison of frozen inputs."""

from dataclasses import asdict
from decimal import Decimal, localcontext

from app.domain.fx import convert
from app.domain.rules import Money, Preference, RuleSet, evaluate, price_field, quotation_field_role, ranking_field, typed_value

ENGINE_VERSION = "comparison-4"

RECOMMENDATION_MESSAGES = {
    "RECOMMENDED": "Ranks first among comparable offers under the saved criteria.",
    "INCOMPLETE_EXTRACTION": "A recommendation needs complete extraction.",
    "NO_MANDATORY_REQUIREMENTS": "Set mandatory requirements to determine which quotations qualify.",
    "NO_COMMERCIAL_PREFERENCES": "No commercial criteria were selected. Choose how to rank the eligible quotations.",
    "INSUFFICIENT_ELIGIBLE_OFFERS": "At least two quotations must meet the mandatory requirements to recommend one.",
    "MISSING_RANKING_RATE": "A missing exchange rate prevents ranking enough eligible quotations.",
    "MISSING_RANKING_DATA": "A selected priority is missing information that could change the recommendation.",
    "TIED": "The comparable quotations tie under the saved criteria.",
}


def price_then_delivery(fields):
    delivery = [field.key for field in fields.values() if quotation_field_role(field) == "delivery"]
    key = "delivery_days" if "delivery_days" in delivery else delivery[0] if len(delivery) == 1 else None
    if not key or not price_field(fields):
        raise ValueError("This comparison needs a price and a delivery field for those criteria.")
    return [Preference(field="normalized_price", direction="MINIMIZE"), Preference(field=key, direction="MINIMIZE")]


def ranking_preferences(inputs, configured):
    if "ranking_preferences" not in inputs:
        return configured.preferences
    return [Preference.model_validate(item) for item in inputs["ranking_preferences"]]


def recommendation_summary(result, inputs):
    if not result:
        return None
    if "recommendation" in result:
        return result["recommendation"]
    configured = RuleSet.model_validate(inputs["requirements"]["definition"])
    fields = {field.key: field for field in configured.fields}
    preferences = ranking_preferences(inputs, configured)
    price = price_field(fields)
    ranked_fields = {ranking_field(fields, item.field) for item in preferences}
    blocked = result.get("ranking_blocked")
    eligible = [row for row in result["rows"] if row["compliance"] == "COMPLIANT"]
    if result.get("ingestion_issues"):
        code = "INCOMPLETE_EXTRACTION"
    elif result["preliminary_candidate"]:
        code = "RECOMMENDED"
    elif not result["mandatory_requirements_configured"]:
        code = "NO_MANDATORY_REQUIREMENTS"
    elif not preferences:
        code = "NO_COMMERCIAL_PREFERENCES"
    elif len(eligible) < 2:
        code = "INSUFFICIENT_ELIGIBLE_OFFERS"
    elif blocked:
        code = "MISSING_RANKING_RATE" if blocked["reason"] == "RATE" else "MISSING_RANKING_DATA"
    elif len(result["ranking"]) >= 2:
        code = "TIED"
    elif any(finding["code"] == "PRICE_NOT_COMPARABLE" and finding.get("field") in ranked_fields
             for row in eligible for finding in row["findings"]):
        code = "MISSING_RANKING_RATE"
    else:
        code = "MISSING_RANKING_DATA"
    criteria = []
    for item in preferences:
        key = ranking_field(fields, item.field)
        field = fields[key]
        label = "Comparable price" if key == price else field.label
        criterion = {"label": label, "direction": item.direction}
        if item.direction == "MINIMIZE" and key == price:
            criterion["display_label"] = "Lowest comparable price"
        elif item.direction == "MINIMIZE" and quotation_field_role(field) == "delivery":
            criterion["display_label"] = "Fastest delivery"
        criteria.append(criterion)
    delivery_keys = [item.field for item in preferences
                     if item.field in fields and quotation_field_role(fields[item.field]) == "delivery"]
    difference = next(iter(result.get("commercial_differences", [])), None)
    basis = None
    if code == "RECOMMENDED" and difference:
        deltas = difference["deltas_from_candidate"]
        basis = {"alternative_revision_id": difference["quote_revision_id"],
                 "price_delta": deltas.get("normalized_price"),
                 "delivery_days_delta": deltas.get(delivery_keys[0]) if len(delivery_keys) == 1 else None}
    return {"code": code, "message": RECOMMENDATION_MESSAGES[code], "criteria": criteria,
            "policy": inputs.get("ranking_policy"), "basis": basis,
            **({"blocked": blocked} if blocked and code.startswith("MISSING_RANKING_") else {})}


def outcome(results: list[dict]):
    mandatory = [rule["status"] for rule in results if rule["mandatory"]]
    if not mandatory:
        return "NO_MANDATORY_REQUIREMENTS"
    if "FAIL" in mandatory:
        return "NONCOMPLIANT"
    if "UNKNOWN" in mandatory:
        return "CLARIFICATION_REQUIRED"
    return "COMPLIANT"


def findings_for(fields, facts, rules):
    findings = []
    for rule in rules:
        if rule["status"] != "PASS":
            findings.append({
                "code": "RULE_" + rule["status"], "field": rule["field"], "rule_id": rule["id"],
                "mandatory": rule["mandatory"], "detail": rule["label"],
            })
    for field in fields.values():
        fact = facts.get(field.key, {})
        if field.report_if_missing and (fact.get("status") != "KNOWN" or fact.get("value") is None):
            findings.append({
                "code": "FIELD_CONFLICT" if fact.get("status") == "CONFLICT" else "FIELD_MISSING",
                "field": field.key, "mandatory": False, "detail": field.label,
            })
    return findings


def commercial(facts, fields, currency, rate):
    converted = {}
    errors = set()
    for key, field in fields.items():
        fact = facts.get(key, {})
        if field.type != "money" or fact.get("status") != "KNOWN":
            continue
        try:
            money = typed_value(field, fact.get("value"))
            value = convert(money, currency, rate) if isinstance(money, Money) else None
        except ValueError:
            value = None
        if value is not None:
            converted[key] = asdict(value)
        else:
            errors.add(key)
    return converted, errors


def score(preferences, fields, facts, money):
    values = []
    for preference in preferences:
        key = ranking_field(fields, preference.field)
        field = fields[key]
        fact = facts.get(key, {})
        value = None
        if key in money:
            value = Decimal(money[key]["amount"])
        elif field.type != "money" and fact.get("status") == "KNOWN":
            try:
                value = Decimal(typed_value(field, fact["value"]))
            except (KeyError, ValueError):
                pass
        values.append(value.copy_negate() if value is not None and preference.direction == "MAXIMIZE" else value)
    return values


def rank_groups(offers, priority, count):
    """Refine equal groups only. Missing values leave their group unordered."""
    if len(offers) < 2 or priority == count:
        return [(offers, None)]
    missing = [identity for values, identity in offers if values[priority] is None]
    if missing:
        return [(offers, (priority, missing))]
    by_value = {}
    for values, identity in offers:
        by_value.setdefault(values[priority], []).append((values, identity))
    return [group for value in sorted(by_value) for group in rank_groups(by_value[value], priority + 1, count)]


def compare(inputs: dict):
    configured = RuleSet.model_validate(inputs["requirements"]["definition"])
    preferences = ranking_preferences(inputs, configured)
    fields = {field.key: field for field in configured.fields}
    price = price_field(fields)
    exclusions = {item["quote_revision_id"]: item for item in inputs["duplicate_decisions"]
                  if item["decision"] == "CONFIRM"}
    rows, comparable = [], []
    for item in inputs["quotes"]:
        revision = item["revision_id"]
        definition = item["definition"]
        label = definition.get("quotation_label", item["label"])
        if revision in exclusions:
            duplicate = exclusions[revision]
            source_copy = bool(definition.get("source_duplicate"))
            amounts = {}
            if source_copy:
                amounts, _ = commercial({fact["field"]: fact for fact in definition["facts"]}, fields,
                                        inputs["comparison_currency"], inputs.get("fx_snapshots", inputs["fx_snapshot"]))
            rows.append({
                "quote_revision_id": revision, "label": label, "label_style": definition.get("label_style"), "compliance": "DUPLICATE", "rules": [],
                "findings": [{"code": "CONFIRMED_DUPLICATE", "detail": duplicate["reason"]}],
                "canonical_quote_revision_id": duplicate["canonical_quote_revision_id"], "normalized_price": amounts.get(price),
                **({"facts": definition["facts"]} if source_copy else {}),
            })
            continue
        facts = {fact["field"]: fact for fact in definition["facts"]}
        rule_results = []
        for rule in configured.rules:
            fact = facts.get(rule.field, {})
            rule_results.append({
                "id": rule.id, "field": rule.field, "label": rule.label, "mandatory": rule.mandatory,
                "status": evaluate(fields[rule.field], rule, fact.get("value"), status=fact.get("status", "UNKNOWN")),
                "evidence_refs": fact.get("evidence_refs", []),
            })
        compliance = outcome(rule_results)
        money, errors = commercial(facts, fields, inputs["comparison_currency"],
                                   inputs.get("fx_snapshots", inputs["fx_snapshot"]))
        findings = findings_for(fields, facts, rule_results)
        for field in sorted(errors):
            findings.append({"code": "PRICE_NOT_COMPARABLE", "field": field,
                             "mandatory": False, "detail": "No compatible currency conversion is available."})
        for finding in definition.get("findings", []):
            item = finding if isinstance(finding, dict) else {"code": "REVIEW_NOTE", "detail": finding}
            findings.append(item | {"mandatory": False})
        rating = score(preferences, fields, facts, money) if compliance == "COMPLIANT" and preferences else []
        row = {
            "quote_revision_id": revision, "label": label, "label_style": definition.get("label_style"), "compliance": compliance,
            "rules": rule_results, "findings": findings,
            "normalized_price": money.get(price), "normalized_amounts": money,
            "commercially_comparable": bool(rating) and rating[0] is not None, "facts": definition["facts"],
        }
        rows.append(row)
        if rating:
            comparable.append((rating, revision))
    unique = len(rows) - len(exclusions)
    table = {row["quote_revision_id"]: row for row in rows}
    groups = rank_groups(comparable, 0, len(preferences))
    leading, missing = groups[0]
    ranking = [revision for group, _ in groups for _, revision in group]
    candidate = leading[0][1] if len(comparable) >= 2 and len(leading) == 1 else None
    blocked = None
    if missing:
        priority, affected = missing
        field = fields[ranking_field(fields, preferences[priority].field)]
        conversion_missing = all(any(finding["code"] == "PRICE_NOT_COMPARABLE" and finding["field"] == field.key
                                     for finding in table[revision]["findings"]) for revision in affected)
        blocked = {"priority": priority + 1, "field": "Comparable price" if field.key == price else field.label,
                   "quotation_revision_ids": affected, "reason": "RATE" if conversion_missing else "DATA"}
    issues = inputs.get("ingestion_issues", [])
    if issues:
        candidate = None
    differences = []
    if candidate:
        baseline = table[candidate]
        baseline_facts = {fact["field"]: fact for fact in baseline["facts"]}
        for revision in ranking[1:]:
            row = table[revision]
            facts = {fact["field"]: fact for fact in row["facts"]}
            deltas = {}
            if row["normalized_price"] and baseline["normalized_price"]:
                value = Decimal(row["normalized_price"]["amount"]) - Decimal(baseline["normalized_price"]["amount"])
                deltas["normalized_price"] = format(value, ".2f")
            for preference in preferences:
                field = fields.get(preference.field)
                left = facts.get(preference.field, {})
                right = baseline_facts.get(preference.field, {})
                if field is not None and field.type in {"integer", "decimal"} and left.get("status") == right.get("status") == "KNOWN":
                    with localcontext() as calculation:
                        calculation.prec = 64
                        deltas[field.key] = format(Decimal(left["value"]) - Decimal(right["value"]), "f")
            differences.append({"quote_revision_id": revision, "deltas_from_candidate": deltas})
    result = {
        "engine_version": ENGINE_VERSION, "comparison_currency": inputs["comparison_currency"],
        "unique_quote_count": unique, "rows": rows, "ranking": ranking,
        "quotation_count": len(rows), "duplicate_count": len(exclusions),
        "compliant_quote_count": sum(row["compliance"] == "COMPLIANT" for row in rows),
        "preliminary_candidate": candidate, "commercial_differences": differences,
        "ingestion_issues": issues,
        **({"ranking_blocked": blocked} if blocked else {}),
        "mandatory_requirements_configured": any(rule.mandatory for rule in configured.rules),
    }
    return result | {"recommendation": recommendation_summary(result, inputs)}
