import unittest

from app.domain.setup import SetupSuggestion, verify_setup


class GroundedSetupTests(unittest.TestCase):
    def setUp(self):
        self.text = "A generator with at least 1,200 kW COP. Compare price and delivery."
        self.draft = {
            "title": "Generator purchase",
            "description": self.text,
            "grounding": [{"rule_id": "capacity", "excerpt": "at least 1,200 kW COP"}],
            "questions": [],
            "requirements": {
                "fields": [{"key": "capacity", "label": "Rated capacity", "type": "rated_capacity",
                            "report_if_missing": True}],
                "rules": [{"id": "capacity", "field": "capacity", "label": "At least 1,200 kW COP",
                           "operator": "rated_capacity_at_least", "mandatory": True, "value": "1200",
                           "unit": "kW", "rating": "COP"}],
                "preferences": [],
            },
        }

    def test_exact_owner_phrase_supports_typed_capacity(self):
        setup = SetupSuggestion.model_validate(self.draft)
        self.assertEqual(verify_setup(setup, self.text)["requirements"]["rules"][0]["value"], "1200")

    def test_spanish_grouping_and_decimal_are_grounded_only_in_declared_convention(self):
        for entered, canonical in (("1.200", "1200"), ("1.200,5", "1200.5"), ("1,2", "1.2")):
            with self.subTest(entered=entered):
                excerpt = f"al menos {entered} kW COP"
                purchase = f"Un generador de {excerpt}. Comparar precio y entrega."
                self.draft["requirements"]["rules"][0]["value"] = canonical
                self.draft["grounding"][0]["excerpt"] = excerpt
                setup = SetupSuggestion.model_validate(self.draft)
                result = verify_setup(setup, purchase, "es")
                self.assertEqual(result["grounding"][0]["excerpt"], excerpt)
                self.assertEqual(result["requirements"]["rules"][0]["value"], canonical)
                with self.assertRaises(ValueError):
                    verify_setup(setup, purchase, "en")

    def test_rejects_fabricated_span_and_unsupported_operating_rating(self):
        self.draft["requirements"]["rules"][0]["rating"] = "PRP"
        with self.assertRaises(ValueError):
            verify_setup(SetupSuggestion.model_validate(self.draft), self.text)
        self.draft["grounding"][0]["excerpt"] = "at least 1,200 kW PRP"
        with self.assertRaises(ValueError):
            verify_setup(SetupSuggestion.model_validate(self.draft), self.text)
