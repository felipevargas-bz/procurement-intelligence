"""Typed procurement fields and deterministic comparisons."""

import operator
import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Currency = Literal["USD", "EUR", "COP"]
Rating = Literal["COP", "PRP", "ESP", "LTP", "UNKNOWN"]
Unit = Literal["kW", "kVA"]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=100)]
FieldType = Literal["text", "integer", "decimal", "boolean", "enum", "money", "rated_capacity"]
Outcome = Literal["PASS", "FAIL", "UNKNOWN"]
CAPACITY = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,2})?")
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
COMPARATORS = {"eq": operator.eq, "gte": operator.ge, "lte": operator.le}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=False)


class Money(Model):
    amount: Annotated[str, StringConstraints(max_length=21)]
    currency: Currency

    @model_validator(mode="after")
    def check_amount(self):
        if not AMOUNT.fullmatch(self.amount) or len(Decimal(self.amount).as_tuple().digits) > 18:
            raise ValueError("Expected a nonnegative money decimal with up to 18 digits and two fractional places")
        return self


class Capacity(Model):
    amount: Annotated[str, StringConstraints(max_length=24)]
    unit: Unit
    rating: Rating

    @model_validator(mode="after")
    def check_amount(self):
        if not CAPACITY.fullmatch(self.amount):
            raise ValueError("Expected a nonnegative capacity decimal")
        return self


class FieldDefinition(Model):
    key: Key
    label: ShortText
    type: FieldType
    report_if_missing: bool
    allowed_values: Annotated[list[ShortText], Field(min_length=1, max_length=50)] | None = None
    unit: Annotated[str, StringConstraints(min_length=1, max_length=24)] | None = None

    @model_validator(mode="after")
    def check_configuration(self):
        if self.type == "enum":
            if self.allowed_values is None or len(set(self.allowed_values)) != len(self.allowed_values):
                raise ValueError("An enum requires distinct allowed values")
        elif self.allowed_values is not None:
            raise ValueError("Allowed values require an enum")
        if self.type == "rated_capacity" and self.unit not in {None, "kW", "kVA"}:
            raise ValueError("Unsupported capacity unit")
        if self.type not in {"integer", "decimal", "rated_capacity"} and self.unit is not None:
            raise ValueError("Units apply to numeric or rated capacity fields")
        return self


def quotation_field_role(field: FieldDefinition) -> str | None:
    words = f"{field.key} {field.label}".lower()
    unit = (field.unit or "").casefold()
    if field.type == "rated_capacity":
        return "capacity"
    if field.type == "money" and re.search(r"price|precio|amount|importe|cost", words):
        return "price"
    if field.type == "integer":
        if unit in {"", "day", "days", "día", "días", "dia", "dias"} and re.search(r"deliver|lead[ _-]time|entrega", words):
            return "delivery"
        if unit in {"", "month", "months", "mes", "meses"} and re.search(r"warranty|garant", words):
            return "warranty"
    return None


Scalar = str | int | bool | Money | Capacity


class RuleBase(Model):
    id: Identifier
    field: Key
    label: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    mandatory: bool


class CompareRule(RuleBase):
    operator: Literal["eq", "gte", "lte"]
    value: Scalar


class MembershipRule(RuleBase):
    operator: Literal["in"]
    value: Annotated[list[Scalar], Field(min_length=1, max_length=50)]


class ExistsRule(RuleBase):
    operator: Literal["exists"]


class RatedRule(RuleBase):
    operator: Literal["rated_capacity_at_least"]
    value: Annotated[str, StringConstraints(max_length=24)]
    unit: Unit
    rating: Literal["COP", "PRP", "ESP", "LTP"]


Rule = Annotated[CompareRule | MembershipRule | ExistsRule | RatedRule, Field(discriminator="operator")]


class Preference(Model):
    field: Key
    direction: Literal["MINIMIZE", "MAXIMIZE"]


def typed_value(field: FieldDefinition, raw: object):
    match field.type:
        case "integer":
            if type(raw) is int and -(2**63) <= raw < 2**63:
                return raw
        case "boolean":
            if type(raw) is bool:
                return raw
        case "text":
            if isinstance(raw, str) and len(raw) <= 4000:
                return raw
        case "enum":
            if isinstance(raw, str) and raw in (field.allowed_values or []):
                return raw
        case "decimal":
            if isinstance(raw, str) and len(raw) <= 40 and NUMBER.fullmatch(raw):
                return Decimal(raw)
        case "money":
            return Money.model_validate(raw)
        case "rated_capacity":
            return Capacity.model_validate(raw)
    raise ValueError(f"Invalid value for field {field.key}")


class RuleSet(Model):
    schema_version: Literal["2.0.0"] = "2.0.0"
    fields: Annotated[list[FieldDefinition], Field(min_length=1, max_length=64)]
    rules: Annotated[list[Rule], Field(max_length=64)]
    preferences: Annotated[list[Preference], Field(max_length=8)]

    @model_validator(mode="after")
    def check_rules(self):
        fields = {field.key: field for field in self.fields}
        if len(fields) != len(self.fields) or len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("Field keys and rule identifiers must be unique")
        resolved = {ranking_field(fields, preference.field) for preference in self.preferences}
        if len(resolved) != len(self.preferences):
            raise ValueError("Preferences must refer to different fields")
        for key in resolved:
            field = fields.get(key)
            if field is None or field.type not in {"integer", "decimal", "money"}:
                raise ValueError("A preference must name a numeric or money field")
        for rule in self.rules:
            field = fields.get(rule.field)
            if field is None:
                raise ValueError(f"Rule {rule.id} references an undefined field")
            if isinstance(rule, RatedRule):
                if field.type != "rated_capacity" or field.unit not in {None, rule.unit}:
                    raise ValueError("Rated capacity threshold has incompatible field or unit")
                Capacity(amount=rule.value, unit=rule.unit, rating=rule.rating)
            elif isinstance(rule, CompareRule):
                if rule.operator != "eq" and field.type not in {"integer", "decimal", "money"}:
                    raise ValueError("Ordered comparison requires a numeric or money field")
                validate_operand(field, rule.value)
            elif isinstance(rule, MembershipRule):
                for option in rule.value:
                    validate_operand(field, option)
        return self


def price_field(fields: dict[str, FieldDefinition]) -> str | None:
    monetary = [key for key, field in fields.items() if field.type == "money"]
    if "price" in monetary:
        return "price"
    return monetary[0] if len(monetary) == 1 else None


def ranking_field(fields: dict[str, FieldDefinition], key: str) -> str | None:
    return price_field(fields) if key == "normalized_price" and key not in fields else key


def validate_operand(field: FieldDefinition, raw: Scalar):
    value = typed_value(field, raw)
    if isinstance(value, Capacity) and (value.rating == "UNKNOWN" or field.unit not in {None, value.unit}):
        raise ValueError("A capacity operand requires a known rating and compatible unit")


def comparable(actual, expected):
    if isinstance(expected, Money):
        if actual.currency != expected.currency:
            return None
        return Decimal(actual.amount), Decimal(expected.amount)
    if isinstance(expected, Capacity):
        if actual.rating != expected.rating or actual.unit != expected.unit or actual.rating == "UNKNOWN":
            return None
        return Decimal(actual.amount), Decimal(expected.amount)
    return actual, expected


def evaluate(field: FieldDefinition, rule: Rule, raw: object, *, status: str = "KNOWN") -> Outcome:
    if status != "KNOWN" or raw is None or isinstance(raw, str) and not raw.strip():
        return "UNKNOWN"
    try:
        actual = typed_value(field, raw)
    except ValueError:
        return "UNKNOWN"
    if isinstance(rule, ExistsRule):
        return "PASS"
    if isinstance(rule, RatedRule):
        operands = comparable(actual, Capacity(amount=rule.value, unit=rule.unit, rating=rule.rating))
        return outcome(operator.ge, operands)
    if isinstance(rule, CompareRule):
        expected = typed_value(field, rule.value)
        return outcome(COMPARATORS[rule.operator], comparable(actual, expected))
    outcomes = [outcome(operator.eq, comparable(actual, typed_value(field, option))) for option in rule.value]
    if "PASS" in outcomes:
        return "PASS"
    return "UNKNOWN" if "UNKNOWN" in outcomes else "FAIL"


def outcome(compare, pair) -> Outcome:
    if pair is None:
        return "UNKNOWN"
    return "PASS" if compare(*pair) else "FAIL"
