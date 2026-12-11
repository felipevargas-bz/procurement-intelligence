"""Structured setup and grounding for the owner's purchase description."""

from decimal import Decimal
import re
from typing import Annotated

from pydantic import Field, StringConstraints

from app.domain.rules import Capacity, CompareRule, FieldDefinition, Identifier, Model, Money, RatedRule, RuleSet, quotation_field_role

Purchase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000,
                                           pattern=r"^[^\x00]*$")]


class ReviewSetup(Model):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160,
                                             pattern=r"^[^\x00]*$")]
    description: Annotated[str, StringConstraints(max_length=4000, pattern=r"^[^\x00]*$")]
    requirements: RuleSet


class Grounding(Model):
    rule_id: Identifier
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=350)]


class UnresolvedRequirement(Model):
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=350)]
    question: Annotated[str, StringConstraints(min_length=1, max_length=250)]


class SetupSuggestion(ReviewSetup):
    unresolved_mandatory: Annotated[list[UnresolvedRequirement], Field(max_length=4)] = []
    grounding: Annotated[list[Grounding], Field(max_length=64)]
    questions: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=250)]], Field(max_length=4)]


def with_quotation_fields(requirements: RuleSet) -> RuleSet:
    fields = list(requirements.fields)
    defaults = (
        ("price", "price", "Quotation price", "money", None),
        ("delivery", "delivery_days", "Delivery", "integer", "days"),
        ("warranty", "warranty_months", "Warranty", "integer", "months"),
    )
    for role, key, label, field_type, unit in defaults:
        matching = next((index for index, field in enumerate(fields) if quotation_field_role(field) == role), None)
        if matching is not None:
            if unit and fields[matching].unit is None:
                fields[matching] = fields[matching].model_copy(update={"unit": unit})
        elif len(fields) < 64 and not any(field.key == key for field in fields):
            fields.append(FieldDefinition(key=key, label=label, type=field_type, unit=unit, report_if_missing=True))
    return requirements.model_copy(update={"fields": fields})


def cited_amount(excerpt: str, amount: str, language: str) -> bool:
    group, point = (".", ",") if language == "es" else (",", ".")
    separator = re.escape(group)
    decimal_point = re.escape(point)
    pattern = rf"-?(?:[1-9][0-9]{{0,2}}(?:{separator}[0-9]{{3}})+|0|[1-9][0-9]*)(?:{decimal_point}[0-9]+)?"
    tokens = re.findall(r"(?<![\w.,])-?[0-9]+(?:(?:[.,])[0-9]+)*(?![\w]|[.,][0-9])", excerpt)
    return any(Decimal(token.replace(group, "").replace(point, ".")) == Decimal(amount)
               for token in tokens if re.fullmatch(pattern, token))


def cited_label(excerpt: str, value: str) -> bool:
    return bool(re.search(rf"\b{re.escape(value)}\b", excerpt, re.IGNORECASE))


def verify_setup(suggestion: SetupSuggestion, purchase: str, language: str = "en"):
    if any(item.excerpt not in purchase for item in suggestion.unresolved_mandatory):
        raise ValueError("Unresolved mandatory conditions must cite the original request")
    anchors = {entry.rule_id: entry.excerpt for entry in suggestion.grounding}
    rules = {rule.id: rule for rule in suggestion.requirements.rules}
    if len(anchors) != len(suggestion.grounding) or set(anchors) != set(rules):
        raise ValueError("Each proposed condition needs exactly one citation")
    for rule_id, excerpt in anchors.items():
        if excerpt not in purchase:
            raise ValueError("A cited phrase was not in the purchase description")
        rule = rules[rule_id]
        if isinstance(rule, RatedRule):
            if not (cited_amount(excerpt, rule.value, language) and cited_label(excerpt, rule.unit)
                    and cited_label(excerpt, rule.rating)):
                raise ValueError("The capacity citation must support the amount, unit and operating rating")
        elif isinstance(rule, CompareRule):
            field = next(field for field in suggestion.requirements.fields if field.key == rule.field)
            raw = rule.value
            if field.type in {"integer", "decimal"} and not cited_amount(excerpt, str(raw), language):
                raise ValueError("The quoted phrase must support the numeric condition")
            if isinstance(raw, Money) and not (cited_amount(excerpt, raw.amount, language) and cited_label(excerpt, raw.currency)):
                raise ValueError("The cited phrase must support the price and currency")
            if isinstance(raw, Capacity) and not (cited_amount(excerpt, raw.amount, language) and cited_label(excerpt, raw.unit)
                                                  and cited_label(excerpt, raw.rating)):
                raise ValueError("The cited phrase must support the capacity and rating")
    return suggestion.model_dump(mode="json", exclude_none=True)
