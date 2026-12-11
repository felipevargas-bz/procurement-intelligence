import copy
import json
from pathlib import Path
import unittest

from app.domain.comparison import compare, price_then_delivery, recommendation_summary
from app.domain.report import markdown
from app.domain.rules import RuleSet

ROOT = Path(__file__).resolve().parents[2]


def reference():
    case = json.loads((ROOT / "fixtures/reference-case.json").read_text())
    return {
        "comparison_currency": case["case"]["comparison_currency"],
        "requirements": {"definition": json.loads((ROOT / case["rules_path"]).read_text())},
        "fx_snapshot": json.loads((ROOT / case["fx_path"]).read_text()),
        "quotes": [{"revision_id": row["id"], "label": row["id"],
                    "definition": json.loads((ROOT / row["proposal_path"]).read_text())}
                   for row in case["quotes"]],
        "duplicate_decisions": [
            {"quote_revision_id": row["duplicate_quote"], "canonical_quote_revision_id": row["canonical_quote"],
             "decision": "CONFIRM", "reason": row["reason"]} for row in case["duplicate_decisions"]
        ],
    }


class Evaluation(unittest.TestCase):
    def test_deterministic_reference(self):
        manifest = reference()
        original = copy.deepcopy(manifest)
        result = compare(manifest)
        self.assertEqual(result, compare(manifest))
        self.assertEqual(manifest, original)
        rows = {row["quote_revision_id"]: row for row in result["rows"]}
        self.assertEqual(rows["quote-a"]["rules"][0]["status"], "PASS")
        self.assertEqual(rows["quote-b"]["rules"][0]["status"], "UNKNOWN")
        self.assertEqual(rows["quote-b"]["normalized_price"]["amount"], "160000.00")
        self.assertEqual(rows["quote-c"]["rules"][0]["status"], "PASS")
        self.assertEqual(rows["quote-c"]["normalized_price"]["amount"], "187000.00")
        self.assertEqual(rows["quote-a2"]["compliance"], "DUPLICATE")
        self.assertEqual(result["unique_quote_count"], 3)
        self.assertEqual(result["ranking"], ["quote-a", "quote-c"])
        self.assertEqual(result["preliminary_candidate"], "quote-a")
        self.assertEqual(result["commercial_differences"][0]["deltas_from_candidate"],
                         {"normalized_price": "2000.00", "delivery_days": "14"})
        self.assertTrue(any(f["code"] == "FIELD_MISSING" and f["field"] == "warranty_months"
                            for f in rows["quote-c"]["findings"]))
        self.assertFalse(next(f["mandatory"] for f in rows["quote-c"]["findings"] if f["field"] == "warranty_months"))
        self.assertEqual(result["recommendation"]["code"], "RECOMMENDED")

    def test_explicit_ranking_choice_and_empty_preferences_share_a_frozen_explanation(self):
        manifest = reference()
        manifest["case_title"] = "Controlled comparison"
        definition = manifest["requirements"]["definition"]
        definition["preferences"] = []
        unranked = compare(manifest)
        self.assertEqual(unranked["compliant_quote_count"], 2)
        self.assertEqual(unranked["recommendation"]["code"], "NO_COMMERCIAL_PREFERENCES")
        self.assertIsNone(unranked["preliminary_candidate"])
        legacy = {key: value for key, value in unranked.items() if key != "recommendation"}
        self.assertEqual(recommendation_summary(legacy, manifest), unranked["recommendation"])
        content = {"case_title": manifest["case_title"], "inputs": manifest, "result": unranked,
                   "issues": [], "assumptions": [], "supplier_question_drafts": []}
        exported = markdown({"content": content, "revision": 2, "status": "FINALIZED"})
        self.assertIn(unranked["recommendation"]["message"], exported.replace("\\.", "."))

        fields = {field.key: field for field in RuleSet.model_validate(definition).fields}
        manifest["ranking_policy"] = "price_then_delivery"
        manifest["ranking_preferences"] = [p.model_dump() for p in price_then_delivery(fields)]
        ranked = compare(manifest)
        self.assertEqual(definition["preferences"], [])
        self.assertEqual(ranked["ranking"], ["quote-a", "quote-c"])
        self.assertEqual(ranked["preliminary_candidate"], "quote-a")
        self.assertEqual(ranked["recommendation"]["policy"], "price_then_delivery")
        self.assertEqual(ranked["recommendation"]["basis"], {
            "alternative_revision_id": "quote-c", "price_delta": "2000.00", "delivery_days_delta": "14",
        })

    def test_missing_ranking_data_and_rates_are_distinct_from_mandatory_eligibility(self):
        manifest = reference()
        manifest["fx_snapshot"] = None
        self.assertEqual(compare(manifest)["recommendation"]["code"], "MISSING_RANKING_RATE")
        manifest = reference()
        quote_c = next(quote for quote in manifest["quotes"] if quote["revision_id"] == "quote-c")
        delivery = next(fact for fact in quote_c["definition"]["facts"] if fact["field"] == "delivery_days")
        delivery.update(status="UNKNOWN", value=None)
        self.assertEqual(compare(manifest)["preliminary_candidate"], "quote-a")
        original_price = next(fact for fact in quote_c["definition"]["facts"] if fact["field"] == "price")
        original_price["value"] = {"amount": "185000", "currency": "USD"}
        blocked = compare(manifest)["recommendation"]
        self.assertEqual(blocked["code"], "MISSING_RANKING_DATA")
        self.assertEqual(blocked["blocked"], {
            "priority": 2, "field": "Delivery days", "quotation_revision_ids": ["quote-c"], "reason": "DATA",
        })
        delivery.update(status="KNOWN", value=21)
        tied = compare(manifest)
        self.assertEqual(tied["recommendation"]["code"], "TIED")
        self.assertIsNone(tied["preliminary_candidate"])
        capacity = next(fact for fact in quote_c["definition"]["facts"] if fact["field"] == "capacity")
        capacity.update(status="UNKNOWN", value=None)
        self.assertEqual(compare(manifest)["recommendation"]["code"], "INSUFFICIENT_ELIGIBLE_OFFERS")

    def test_price_and_delivery_orders_use_normalized_amounts(self):
        manifest = reference()
        manifest["fx_snapshot"]["rate"] = "1.0855"
        priced = compare(manifest)
        self.assertEqual(priced["preliminary_candidate"], "quote-c")
        self.assertEqual(next(row["normalized_price"]["amount"] for row in priced["rows"]
                              if row["quote_revision_id"] == "quote-c"), "184535.00")
        self.assertEqual(priced["recommendation"]["criteria"][0]["display_label"], "Lowest comparable price")
        manifest["requirements"]["definition"]["preferences"].reverse()
        delivery_first = compare(manifest)
        self.assertEqual(delivery_first["preliminary_candidate"], "quote-a")
        self.assertEqual(delivery_first["recommendation"]["criteria"][0]["display_label"], "Fastest delivery")

    def test_source_copy_keeps_its_price_and_partial_extraction_withholds_recommendation(self):
        manifest = reference()
        duplicate = next(quote for quote in manifest["quotes"] if quote["revision_id"] == "quote-a2")
        duplicate["definition"]["source_duplicate"] = {"canonical_quote_revision_id": "quote-a"}
        manifest["ingestion_issues"] = [{"code": "PARTIAL_EXTRACTION", "unresolved_offers": ["Unverified"]}]
        result = compare(manifest)
        rows = {row["quote_revision_id"]: row for row in result["rows"]}
        self.assertEqual(rows["quote-a2"]["normalized_price"], rows["quote-a"]["normalized_price"])
        self.assertEqual(rows["quote-a2"]["compliance"], "DUPLICATE")
        self.assertEqual((result["quotation_count"], result["unique_quote_count"], result["duplicate_count"],
                          result["compliant_quote_count"]), (4, 3, 1, 2))
        self.assertEqual(result["ranking"], ["quote-a", "quote-c"])
        self.assertIsNone(result["preliminary_candidate"])
        self.assertEqual(result["ingestion_issues"], manifest["ingestion_issues"])

    def test_generic_mandatory_behavior(self):
        def quote(identifier, value):
            return {"revision_id": identifier, "label": identifier, "definition": {"facts": [
                {"field": "memory", "status": "KNOWN" if value else "UNKNOWN", "value": value, "evidence_refs": []},
            ]}}

        schema = {
            "fields": [{"key": "memory", "type": "integer", "label": "RAM", "report_if_missing": True}],
            "rules": [{"id": "ram", "field": "memory", "operator": "gte", "value": 32,
                       "mandatory": True, "label": "Minimum RAM"}],
            "preferences": [],
        }
        manifest = {"comparison_currency": "USD", "requirements": {"definition": schema},
                    "fx_snapshot": None, "quotes": [quote("low", 16), quote("good", 48), quote("missing", None)],
                    "duplicate_decisions": []}
        actual = compare(manifest)
        self.assertEqual([row["compliance"] for row in actual["rows"]],
                         ["NONCOMPLIANT", "COMPLIANT", "CLARIFICATION_REQUIRED"])
        schema["rules"] = []
        self.assertEqual(compare(manifest)["rows"][0]["compliance"], "NO_MANDATORY_REQUIREMENTS")
        self.assertIsNone(compare(manifest)["preliminary_candidate"])


if __name__ == "__main__":
    unittest.main()
