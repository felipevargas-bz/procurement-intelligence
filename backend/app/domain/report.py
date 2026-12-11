"""Render reproducible report content without executable markup or model calculations."""

from decimal import Decimal
from hashlib import sha256
from html import escape
import json
import re

from typing import Literal

from app.domain.comparison import recommendation_summary
from app.domain.rules import RatedRule, RuleSet

MAX_EXPORT = 4 * 1024 * 1024
Locale = Literal["en", "es"]
SPANISH = {
    "Report revision": "Versión del informe",
    "Finalized": "Finalizado",
    "Draft": "Borrador",
    "Comparison": "Comparación",
    "Quotation": "Cotización",
    "Requirement outcome": "Cumplimiento de requisitos",
    "Normalized price": "Precio convertido",
    "Unavailable": "No disponible",
    "Compliant": "Cumple los requisitos",
    "Noncompliant": "Incumple un requisito obligatorio",
    "Clarification Required": "Requiere aclaración",
    "No Mandatory Requirements": "Sin requisitos obligatorios",
    "Duplicate": "Duplicado",
    "PASS": "Cumple",
    "FAIL": "Incumple",
    "UNKNOWN": "Desconocido",
    "Preliminary candidate": "Candidato preliminar",
    "No preliminary recommendation": "Sin recomendación preliminar",
    "Ranks first among comparable offers under the saved criteria.": "Ocupa el primer lugar entre las ofertas comparables con los criterios guardados.",
    "A recommendation needs complete extraction.": "La extracción debe completarse para recomendar una cotización.",
    "Set mandatory requirements to determine which quotations qualify.": "Define los requisitos obligatorios para determinar qué cotizaciones cumplen.",
    "No commercial criteria were selected. Choose how to rank the eligible quotations.": "No se eligieron criterios comerciales. Elige cómo ordenar las cotizaciones que cumplen.",
    "At least two quotations must meet the mandatory requirements to recommend one.": "Se necesitan al menos dos cotizaciones que cumplan los requisitos obligatorios para recomendar una.",
    "A missing exchange rate prevents ranking enough eligible quotations.": "Falta una tasa de cambio para ordenar suficientes cotizaciones que cumplen.",
    "At least two eligible quotations need values for all selected criteria.": "Al menos dos cotizaciones que cumplen deben tener datos para todos los criterios elegidos.",
    "The comparable quotations tie under the saved criteria.": "Las cotizaciones comparables empatan según los criterios guardados.",
    "Priorities": "Prioridades",
    "Lowest comparable price": "Menor precio comparable",
    "Fastest delivery": "Entrega más rápida",
    "Lower {field}": "Menor valor en {field}",
    "Higher {field}": "Mayor valor en {field}",
    "A selected priority is missing information that could change the recommendation.": "Faltan datos de una prioridad que podrían cambiar la recomendación.",
    "Priority {number} ({criterion}): missing information for {quotations}.": "Prioridad {number} ({criterion}): faltan datos de {quotations}.",
    "Priority {number} ({criterion}): a conversion rate is missing for {quotations}.": "Prioridad {number} ({criterion}): falta una tasa de conversión para {quotations}.",
    "Awaiting technical clarification: {quotations}.": "Pendientes de aclaración técnica: {quotations}.",
    "Ranking criteria in order": "Criterios en orden de prioridad",
    "Lower first": "Menor primero",
    "Higher first": "Mayor primero",
    "Comparable price": "Precio comparable",
    "Extraction is incomplete": "La extracción está incompleta",
    "Review source processing before relying on this comparison.": "Revisa el procesamiento de las fuentes antes de basarte en esta comparación.",
    "Could not link {label} to {target}.": "No se pudo vincular {label} con {target}.",
    "Could not verify quotation {label} from the source.": "No se pudo verificar la cotización {label} en el original.",
    "Some information in this source was not extracted or is still being processed.": "Parte de esta fuente quedó sin extraer o sigue procesándose.",
    "Duplicate of {quotation}": "Duplicado de {quotation}",
    "Costs {amount} less than {quotation}.": "Cuesta {amount} menos que {quotation}.",
    "Costs {amount} more than {quotation}.": "Cuesta {amount} más que {quotation}.",
    "Arrives {days} days earlier than {quotation}.": "Llega {days} días antes que {quotation}.",
    "Arrives {days} days later than {quotation}.": "Llega {days} días después que {quotation}.",
    "Quotations: {total} · Unique alternatives: {unique} · Duplicates: {duplicates} · Meets requirements: {eligible}":
        "Cotizaciones: {total} · Alternativas únicas: {unique} · Duplicadas: {duplicates} · Cumplen los requisitos: {eligible}",
    "Confirmed requirements": "Requisitos confirmados",
    "Required": "Obligatorio",
    "Optional": "Opcional",
    "Inputs and assumptions": "Datos y supuestos",
    "Exchange rate": "Tasa de cambio",
    "PROVIDED": "Proporcionada",
    "MANUAL": "Manual",
    "EXTERNAL": "Externa",
    "Reference date not supplied": "Sin fecha de referencia",
    "No currency conversion was selected.": "No se seleccionó una conversión de moneda.",
    "Original monetary amounts and currencies are retained alongside the selected rate.":
        "Se conservan los importes y las monedas originales junto con la tasa seleccionada.",
    "Rated capacities are compared only within the specified unit and operating rating.":
        "Las capacidades nominales se comparan dentro de la unidad y el régimen de operación indicados.",
    "The comparison applies the saved rules to owner-confirmed facts.":
        "La comparación aplica las reglas guardadas a los datos confirmados por el propietario.",
    "Duplicate decisions": "Decisiones sobre duplicados",
    "CONFIRM": "Confirmado",
    "REJECT": "Descartado",
    "Findings": "Hallazgos",
    "Case": "Comparación",
    "Evidence": "Evidencia",
    "Not extracted": "Sin extraer",
    "Unreadable": "Ilegible",
    "Conflicting readings": "Lecturas contradictorias",
    "Owner entered": "Registrado por el propietario",
    "Additional detail": "Detalle adicional",
    "AI suggestion": "Sugerencia de IA",
    "Not provided": "Sin informar",
    "operating rating not provided": "régimen de operación sin informar",
    "Yes": "Sí",
    "No": "No",
    "page": "página",
    "characters": "caracteres",
    "Supplier clarification drafts": "Borradores de aclaración para proveedores",
    "Drafts remain unsent.": "Los borradores están pendientes de envío.",
    "Owner note": "Nota del propietario",
    "Delivery": "Entrega",
    "Warranty": "Garantía",
    "Quotation price": "Precio cotizado",
    "Rated capacity": "Capacidad nominal",
    "days": "días",
    "months": "meses",
    "the requested field": "el campo solicitado",
    "Please provide the rated capacity in {unit} at the {rating} operating rating.":
        "Indique la capacidad nominal en {unit} para el régimen de operación {rating}.",
    "Please clarify {field} and include the relevant quotation or specification reference.":
        "Aclare el dato «{field}» e incluya la referencia de la cotización o especificación correspondiente.",
    "Please confirm {field} and cite the applicable quotation or specification.":
        "Confirme el dato «{field}» y cite la cotización o especificación correspondiente.",
    "Please confirm the quoted amount and billing currency so it can be compared in {currency}.":
        "Confirme el importe cotizado y la moneda de facturación para poder compararlo en {currency}.",
    "{field} was not established in the reviewed quotation.":
        "La cotización revisada no permite determinar «{field}».",
    "The available readings disagree about {field}.": "Las lecturas disponibles difieren sobre «{field}».",
    "The reviewed quote does not establish this condition: {detail}.":
        "La cotización revisada no acredita esta condición: {detail}.",
    "The quote does not meet this condition: {detail}.": "La cotización incumple esta condición: {detail}.",
    "Review the original quotation to establish {field}.":
        "Revisa la cotización original para determinar «{field}».",
    "The case has no mandatory requirements.": "La comparación no tiene requisitos obligatorios.",
    "No compatible currency conversion is available.": "No hay una conversión de moneda compatible.",
    "Derived exchange rate": "Tasa cruzada calculada",
    "Duplicate of quotation {quotation}": "Duplicado de la cotización {quotation}",
}


def translate(locale: Locale, message: str, **values: str) -> str:
    template = SPANISH.get(message, message) if locale == "es" else message
    return template.format(**values) if values else template


def issue_id(revision, index, finding):
    canonical = json.dumps([revision, index, finding], sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode()).hexdigest()


def clarification(finding, fields, rules, locale: Locale = "en"):
    code = finding["code"]
    field = fields.get(finding.get("field"))
    name = translate(locale, field.label if field else "the requested field")
    if code == "RULE_UNKNOWN":
        rule = rules.get(finding.get("rule_id"))
        if isinstance(rule, RatedRule):
            return translate(locale, "Please provide the rated capacity in {unit} at the {rating} operating rating.",
                             unit=rule.unit, rating=rule.rating)
        return translate(locale, "Please clarify {field} and include the relevant quotation or specification reference.",
                         field=name)
    if code in {"FIELD_MISSING", "FIELD_CONFLICT"}:
        return translate(locale, "Please confirm {field} and cite the applicable quotation or specification.", field=name)
    return None


def draft_report(analysis):
    frozen = analysis.manifest
    result = analysis.result
    schema = RuleSet.model_validate(frozen["requirements"]["definition"])
    fields = {field.key: field for field in schema.fields}
    rules = {rule.id: rule for rule in schema.rules}
    definitions = {item["revision_id"]: item["definition"] for item in frozen["quotes"]}
    issues, drafts = [], []
    for row in result["rows"]:
        questions = {}
        definition = definitions.get(row["quote_revision_id"], {})
        facts = {fact["field"]: fact for fact in definition.get("facts", [])}
        findings = list(row["findings"])
        if row["compliance"] != "DUPLICATE":
            for field in fields.values():
                fact = facts.get(field.key, {})
                if ("warranty" in field.key.casefold() or "warranty" in field.label.casefold()
                        or "garantía" in field.label.casefold()) and fact.get("missing_kind") in {"NOT_PROVIDED", "EXPLICIT_UNKNOWN"}:
                    if not any(item.get("field") == field.key and item["code"] == "FIELD_MISSING" for item in findings):
                        findings.append({"code": "FIELD_MISSING", "field": field.key,
                                         "mandatory": False, "detail": field.label})
        for index, finding in enumerate(findings):
            identity = issue_id(row["quote_revision_id"], index, finding)
            fact = facts.get(finding.get("field"), {})
            if finding["code"] in {"FIELD_MISSING", "RULE_UNKNOWN"} and fact.get("status") == "UNKNOWN":
                missing = fact.get("missing_kind")
                if missing in {"NOT_EXTRACTED", "UNREADABLE"} or (
                    missing is None and definition.get("coverage_complete") is False and not fact.get("owner_assertion")
                ):
                    finding = finding | {
                        "code": "REVIEW_NEEDED",
                        "detail": f"Review the original quotation to establish {fields[fact['field']].label}.",
                    }
            issues.append(finding | {
                "id": identity, "quote_revision_id": row["quote_revision_id"], "quotation": row["label"],
                "acknowledge": row["compliance"] != "DUPLICATE" and finding["code"] != "RULE_FAIL",
            })
            prompt = clarification(finding, fields, rules)
            if prompt:
                questions.setdefault(prompt, []).append(identity)
        if questions:
            drafts.append({
                "quote_revision_id": row["quote_revision_id"], "quotation": row["label"], "status": "UNSENT",
                "questions": [{"text": prompt, "issue_ids": identities} for prompt, identities in questions.items()],
            })
    if not result["mandatory_requirements_configured"]:
        issue = {"code": "NO_MANDATORY_REQUIREMENTS", "detail": "The case has no mandatory requirements."}
        issues.append(issue | {"id": issue_id(str(analysis.id), 0, issue), "acknowledge": True})
    return {
        "schema_version": "2.0.0", "analysis_id": str(analysis.id), "input_hash": analysis.input_hash,
        "result_hash": analysis.result_hash, "case_title": frozen["case_title"], "inputs": frozen,
        "result": result, "issues": issues, "supplier_question_drafts": drafts,
        "assumptions": [
            "Original monetary amounts and currencies are retained alongside the selected rate.",
            *(["Rated capacities are compared only within the specified unit and operating rating."]
              if any(field.type == "rated_capacity" for field in schema.fields) else []),
            "The comparison applies the saved rules to owner-confirmed facts.",
        ],
    }


def word(value):
    if value is None:
        return "Unavailable"
    value = " ".join(str(value).split())
    return re.sub(r"([\\`*_{}\[\]()#+.!|:~-])", r"\\\1", escape(value, quote=False))


def readable_fact(value, unit=None, locale: Locale = "en"):
    if value is None:
        return translate(locale, "Not provided")
    if isinstance(value, dict) and "amount" in value:
        if "currency" in value:
            return f"{value['currency']} {value['amount']}"
        rating = value.get("rating")
        suffix = (" · " + translate(locale, "operating rating not provided")
                  if rating in {None, "UNKNOWN"} else f" {rating}")
        return f"{value['amount']} {value.get('unit', '')}{suffix}"
    if isinstance(value, bool):
        return translate(locale, "Yes" if value else "No")
    return f"{value} {translate(locale, unit)}" if unit else str(value)


def finding_sentence(finding, fields, locale: Locale = "en"):
    field = fields.get(finding.get("field"))
    name = field.label if field else finding.get("field")
    name = translate(locale, name) if name else None
    code = finding.get("code")
    if code == "FIELD_MISSING" and name:
        return translate(locale, "{field} was not established in the reviewed quotation.", field=name)
    if code == "FIELD_CONFLICT" and name:
        return translate(locale, "The available readings disagree about {field}.", field=name)
    if code == "RULE_UNKNOWN":
        return translate(locale, "The reviewed quote does not establish this condition: {detail}.",
                         detail=translate(locale, finding["detail"]))
    if code == "RULE_FAIL":
        return translate(locale, "The quote does not meet this condition: {detail}.",
                         detail=translate(locale, finding["detail"]))
    if locale == "es" and code == "REVIEW_NEEDED" and name:
        return translate(locale, "Review the original quotation to establish {field}.", field=name)
    return translate(locale, finding["detail"])


def question_translations(report):
    content = report["content"]
    if not content["supplier_question_drafts"]:
        return {}
    inputs = content["inputs"]
    schema = RuleSet.model_validate(inputs["requirements"]["definition"])
    fields = {field.key: field for field in schema.fields}
    rules = {rule.id: rule for rule in schema.rules}
    issues = {issue["id"]: issue for issue in content["issues"]}
    translated = {}
    for draft in content["supplier_question_drafts"]:
        values = {}
        for index, question in enumerate(draft["questions"]):
            if question.get("owner_edited"):
                continue
            for identity in question.get("issue_ids", []):
                issue = issues.get(identity)
                if issue and question["text"] == clarification(issue, fields, rules):
                    values[index] = clarification(issue, fields, rules, "es")
                    break
        if values:
            translated[draft["quote_revision_id"]] = values
    return translated


def markdown(report, locale: Locale = "en"):
    def t(message, **values):
        return translate(locale, message, **values)

    content = report["content"]
    result = content["result"]
    definition = RuleSet.model_validate(content["inputs"]["requirements"]["definition"])
    fields = {field.key: field for field in definition.fields}
    lines = [
        "# " + word(content["case_title"]),
        "", f"{t('Report revision')} {report['revision']} · {t(report['status'].title())}",
        "", "## " + t("Comparison"),
        "",
    ]
    if content["inputs"].get("case_description"):
        lines[2:2] = [word(content["inputs"]["case_description"]), ""]
    if "quotation_count" in result:
        lines.extend([
            word(t("Quotations: {total} · Unique alternatives: {unique} · Duplicates: {duplicates} · Meets requirements: {eligible}",
                   total=result["quotation_count"], unique=result["unique_quote_count"], duplicates=result["duplicate_count"],
                   eligible=result["compliant_quote_count"])), "",
        ])
    lines.extend([f"| {t('Quotation')} | {t('Requirement outcome')} | {t('Normalized price')} |", "| --- | --- | --- |"])
    rows = {row["quote_revision_id"]: row for row in result["rows"]}
    for row in result["rows"]:
        price = row["normalized_price"]
        label = f"{price['currency']} {price['amount']}" if price else t("Unavailable")
        original = rows.get(row.get("canonical_quote_revision_id"))
        outcome = t("Duplicate of {quotation}", quotation=original["label"]) if original else t(row["compliance"].replace("_", " ").title())
        lines.append(f"| {word(row['label'])} | {word(outcome)} | {word(label)} |")
        for rule in row["rules"]:
            lines.append(f"| {word(t(rule['label']))} | {word(t(rule['status']))} | |")
    candidate = next((row["label"] for row in result["rows"]
                      if row["quote_revision_id"] == result["preliminary_candidate"]), None)
    decision = recommendation_summary(result, content["inputs"])
    title = t("Preliminary candidate") + " · " + word(candidate) if candidate else t("No preliminary recommendation")
    lines.extend(["", "### " + title, word(t(decision["message"]))])
    if candidate and (pending := [row["label"] for row in result["rows"] if row["compliance"] == "CLARIFICATION_REQUIRED"]):
        lines.append(word(t("Awaiting technical clarification: {quotations}.", quotations=", ".join(pending))))
    if blocked := decision.get("blocked"):
        message = ("Priority {number} ({criterion}): a conversion rate is missing for {quotations}."
                   if blocked["reason"] == "RATE" else "Priority {number} ({criterion}): missing information for {quotations}.")
        lines.append(word(t(message, number=blocked["priority"], criterion=t(blocked["field"]),
                            quotations=", ".join(rows[identity]["label"] for identity in blocked["quotation_revision_ids"]))))
    if decision["criteria"]:
        lines.extend(["", t("Priorities")])
        for index, criterion in enumerate(decision["criteria"], 1):
            label = (t(criterion["display_label"]) if criterion.get("display_label") else
                     t("Lower {field}" if criterion["direction"] == "MINIMIZE" else "Higher {field}", field=t(criterion["label"])))
            lines.append(f"{index}. " + word(label))
    if basis := decision["basis"]:
        alternative = rows[basis["alternative_revision_id"]]["label"]
        for key, positive, negative in (
            ("price_delta", "Costs {amount} less than {quotation}.", "Costs {amount} more than {quotation}."),
            ("delivery_days_delta", "Arrives {days} days earlier than {quotation}.", "Arrives {days} days later than {quotation}."),
        ):
            delta = Decimal(basis[key] or "0")
            if delta:
                amount = format(abs(delta), "f")
                lines.append("- " + word(t(positive if delta > 0 else negative,
                                           amount=f"{result['comparison_currency']} {amount}", days=amount, quotation=alternative)))
    if issues := result.get("ingestion_issues"):
        lines.extend(["", "## " + t("Extraction is incomplete"), t("Review source processing before relying on this comparison.")])
        for issue in issues:
            notes = [t("Could not link {label} to {target}.", **copy) for copy in issue["unresolved_copies"]]
            notes.extend(t("Could not verify quotation {label} from the source.", label=label)
                         for label in issue["unresolved_offers"])
            if not notes:
                notes.append(t("Some information in this source was not extracted or is still being processed."))
            lines.extend("- " + word(note) for note in notes)
    lines.extend(["", "## " + t("Confirmed requirements"), ""])
    lines.extend("- " + word(t(rule.label)) + " · " + t("Required" if rule.mandatory else "Optional")
                 for rule in definition.rules)
    lines.extend(["", "## " + t("Inputs and assumptions"), ""])
    original_fx = content["inputs"]["fx_snapshot"]
    fx_rates = content["inputs"].get("fx_snapshots", [original_fx] if original_fx else [])
    for fx in fx_rates:
        lines.extend([
            "", f"{t('Exchange rate')} · 1 {word(fx['base_currency'])} = {word(fx['rate'])} {word(fx['quote_currency'])}",
            word(t(fx["mode"])) + " · " + word(fx["effective_date"] or t("Reference date not supplied")),
            word(fx["source_note"]),
        ])
    if not fx_rates:
        lines.extend(["", t("No currency conversion was selected.")])
    for fx in content["inputs"].get("fx_cross_rates", []):
        lines.extend(["", f"{t('Derived exchange rate')} · 1 {word(fx['base_currency'])} = {word(fx['rate'])} {word(fx['quote_currency'])}"])
    lines.extend(["", *("- " + word(t(item)) for item in content["assumptions"])])
    decisions = content["inputs"]["duplicate_decisions"]
    if decisions:
        lines.extend(["", "### " + t("Duplicate decisions"), ""])
        for item in decisions:
            lines.append("- " + word(t(item["decision"])) + " · " + word(item["reason"]))
    for item in content["inputs"].get("declared_duplicates", []):
        lines.append("- " + word(item["label"]) + " · " +
                     word(t("Duplicate of quotation {quotation}", quotation=item["target"])) +
                     " · " + word(item["evidence"]["excerpt"]))
    lines.extend(["", "## " + t("Findings"), ""])
    for issue in content["issues"]:
        lines.append("- " + word(issue.get("quotation", t("Case"))) + " · " + word(finding_sentence(issue, fields, locale)))
    lines.extend(["", "## " + t("Evidence"), ""])
    for item in content["inputs"]["quotes"]:
        definition = item["definition"]
        lines.append("### " + word(definition.get("quotation_label", item["label"])))
        for fact in definition.get("facts", []):
            field = fields.get(fact["field"])
            value = (t("Not extracted") if fact.get("missing_kind") == "NOT_EXTRACTED" else t("Unreadable")
                     if fact.get("missing_kind") == "UNREADABLE" else t("Conflicting readings")
                     if fact.get("status") == "CONFLICT" else readable_fact(fact["value"], field.unit if field else None, locale))
            provenance = " · " + t("Owner entered") if fact.get("owner_assertion") else ""
            lines.append("- " + word(t(field.label if field else "Additional detail")) + " · " + word(value) + provenance)
        for detail in definition.get("additional_details", []):
            lines.append("- " + word(detail["label"]) + " · " + word(detail["value"]) + " · " +
                         t("AI suggestion") + " · " + word(detail["evidence"]["excerpt"]))
        for evidence in definition.get("evidence", []):
            location = (f"{t('page')} {evidence['page']}" if evidence["kind"] == "PAGE_REGION"
                        else f"{t('characters')} {evidence['start']}–{evidence['end']}")
            lines.append("- " + word(evidence["source_id"]) + " · " + word(location) + " · " + word(evidence["excerpt"]))
        lines.append("")
    lines.extend(["## " + t("Supplier clarification drafts"), "", t("Drafts remain unsent."), ""])
    localized_questions = question_translations(report) if locale == "es" else {}
    for draft in content["supplier_question_drafts"]:
        lines.append("### " + word(draft["quotation"]))
        translations = localized_questions.get(draft["quote_revision_id"], {})
        lines.extend("- " + word(translations.get(index, question["text"]))
                     for index, question in enumerate(draft["questions"]))
        lines.append("")
    if content.get("owner_note"):
        lines.extend(["## " + t("Owner note"), "", word(content["owner_note"]), ""])
    return "\n".join(lines) + "\n"
