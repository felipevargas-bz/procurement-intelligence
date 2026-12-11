from pathlib import Path
import json
import unittest

from pydantic import ValidationError

from app.domain.rules import RuleSet, evaluate

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def definition(kind, operator, operand=None, field_options=None, rule_options=None):
    field = {"key": "measurement", "label": "Measurement", "type": kind, "report_if_missing": True}
    rule = {"id": "threshold", "field": "measurement", "label": "Threshold", "mandatory": True, "operator": operator}
    if operator != "exists":
        rule["value"] = operand
    return {"fields": [field | (field_options or {})], "rules": [rule | (rule_options or {})], "preferences": []}


class RuleTests(unittest.TestCase):
    def check(self, configured, facts):
        rules = RuleSet.model_validate(configured)
        for raw, expected in facts:
            with self.subTest(raw=raw):
                self.assertEqual(evaluate(rules.fields[0], rules.rules[0], raw), expected)

    def test_generic_case_fixture(self):
        fixture = json.loads((FIXTURES / "internal-genericity.json").read_text())
        rule = fixture["rule"]
        data = definition(fixture["field"]["type"], rule["operator"], rule["value"])
        self.check(data, [(item["value"], item["expected"]) for item in fixture["cases"]])

    def test_ratings_are_never_converted(self):
        data = definition("rated_capacity", "rated_capacity_at_least", "1200", rule_options={"unit": "kW", "rating": "COP"})
        self.check(data, [
            ({"amount": "1500", "unit": "kVA", "rating": "PRP"}, "UNKNOWN"),
            ({"amount": "1199.99", "unit": "kW", "rating": "COP"}, "FAIL"),
            ({"amount": "1200.00", "unit": "kW", "rating": "COP"}, "PASS"),
        ])

    def test_comparisons_membership_and_existence(self):
        self.check(definition("boolean", "eq", False), [(False, "PASS"), (True, "FAIL"), (0, "UNKNOWN")])
        self.check(definition("decimal", "lte", "0.10"), [("0.1", "PASS"), ("0.10000001", "FAIL"), (0.1, "UNKNOWN")])
        self.check(definition("enum", "in", ["Blue", "Green"], field_options={"allowed_values": ["Blue", "Green", "Red"]}),
                   [("Green", "PASS"), ("Red", "FAIL"), ("Black", "UNKNOWN")])
        self.check(definition("text", "exists"), [("", "UNKNOWN"), ("", "UNKNOWN"), ("Included", "PASS")])
        self.check(definition("money", "gte", {"amount": "100.00", "currency": "EUR"}),
                   [({"amount": "100", "currency": "USD"}, "UNKNOWN"), ({"amount": "100", "currency": "EUR"}, "PASS")])
        rules = RuleSet.model_validate(definition("integer", "exists"))
        self.assertEqual(evaluate(rules.fields[0], rules.rules[0], 32, status="CONFLICT"), "UNKNOWN")

    def test_rejects_unsafe_operators_and_incompatible_operands(self):
        for value in (
            definition("integer", "eval", "x + 2"),
            definition("boolean", "gte", False),
            definition("integer", "gte", "16"),
            definition("enum", "in", ["other"], field_options={"allowed_values": ["first"]}),
            definition("rated_capacity", "rated_capacity_at_least", "1",
                       field_options={"unit": "kVA"}, rule_options={"unit": "kW", "rating": "COP"}),
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                RuleSet.model_validate(value)


if __name__ == "__main__":
    unittest.main()
