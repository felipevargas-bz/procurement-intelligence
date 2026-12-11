"""Ground offers, copies and rates in their independent original passages."""

from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from app.ai.pasted_processing import omit_repeated_details
from app.ai.pasted_quotes import (
    anchored_passages, context_items, hinted_value, locate_passages, parse_offers, proof, prose_passages, validated_segmentation,
)
from app.domain.rules import FieldDefinition, RuleSet
from app.domain.setup import with_quotation_fields


class PastedQuotationsTest(TestCase):
    def setUp(self):
        self.fields = {key: FieldDefinition(key=key, type=kind, label=key, report_if_missing=True)
                       for key, kind in (("capacity", "rated_capacity"), ("price", "money"),
                                         ("delivery_days", "integer"), ("warranty_months", "integer"))}

    def source(self, content):
        digest = sha256(content.encode()).hexdigest()
        return SimpleNamespace(id=uuid4(), revision=2, content_hash=digest, text_hash=digest,
                               label="Pasted text", text=content)

    def test_reference_values_and_proof(self):
        value = Path("fixtures/sources/generators-pasted-es.txt").read_text(encoding="utf-8")
        source = self.source(value)
        rates, duplicates = context_items(source, "es")
        offers, unresolved = parse_offers(source, self.fields, "es", anchored_passages(value), rates, duplicates)
        self.assertEqual([entry["quotation_label"] for entry in offers], ["A", "B", "C"])
        self.assertEqual(unresolved, [])
        self.assertEqual([(item["label"], item["target"]) for item in duplicates], [("A2", "A")])
        self.assertEqual((rates[0]["base_currency"], rates[0]["quote_currency"], rates[0]["rate"]), ("EUR", "USD", "1.10"))
        facts = [{fact["field"]: fact for fact in entry["facts"]} for entry in offers]
        self.assertEqual(facts[0]["price"]["value"], {"amount": "185000", "currency": "USD"})
        self.assertEqual(facts[1]["capacity"]["value"], {"amount": "1500", "rating": "PRP", "unit": "kVA"})
        self.assertEqual(facts[0]["warranty_months"]["value"], 12)
        self.assertEqual(facts[1]["warranty_months"]["missing_kind"], "NOT_PROVIDED")
        self.assertEqual(facts[2]["warranty_months"]["missing_kind"], "EXPLICIT_UNKNOWN")
        for offer in offers:
            for pointer in offer["evidence"]:
                self.assertEqual(pointer["source_revision"], 2)
                self.assertEqual(value[pointer["start"]:pointer["end"]], pointer["excerpt"])
                self.assertGreaterEqual(pointer["start"], offer["candidate_start"])
                self.assertLessEqual(pointer["end"], offer["candidate_end"])

    def test_inline_first_offer_after_purchase_context(self):
        value = Path("fixtures/sources/generators-inline.txt").read_text(encoding="utf-8").rstrip("\n")
        for content, names in (
            (value, ["A", "B", "C", "A2"]),
            (value.replace("COP. A:", "COP.\nA:").replace("; B:", ";\nB:"), ["A", "B", "C", "A2"]),
            (value.replace(". A:", ". Oferta Uno:").replace("; A2: copia exacta de A.", "; A2:\ncopia exacta de Oferta Uno."),
             ["Oferta Uno", "B", "C", "A2"]),
        ):
            with self.subTest(names=names, text=content):
                source = self.source(content)
                rates, copies = context_items(source, "es")
                passages = anchored_passages(content)
                self.assertEqual([item[0] for item in passages], names)
                offers, unresolved = parse_offers(source, self.fields, "es", passages, rates, copies)
                self.assertEqual([item["quotation_label"] for item in offers], names[:3])
                self.assertEqual(unresolved, [])
                self.assertEqual([(item["label"], item["target"]) for item in copies], [(names[3], names[0])])
                self.assertEqual(rates[0]["rate"], "1.10")
                self.assertTrue(rates[0]["fictional"])
                facts = [{fact["field"]: fact["value"] for fact in offer["facts"]} for offer in offers]
                self.assertEqual([item["delivery_days"] for item in facts], [21, 14, 35])
                self.assertEqual(facts[0]["capacity"]["rating"], "COP")
                self.assertEqual(facts[2]["price"], {"amount": "170000", "currency": "EUR"})

    def test_one_malformed_provider_candidate_does_not_discard_grounded_siblings(self):
        source = self.source("Taller Rojo ofrece 800 kW COP por USD 82.000. Taller Azul propone 900 kW PRP por EUR 96.000.")
        first, second = source.text.split(". ", 1)
        data = validated_segmentation({"offers": [
            {"label": "Taller Rojo", "excerpt": first, "fields": {}},
            {"label": 3, "excerpt": "invented"},
            {"label": "Taller Azul", "excerpt": second},
            {"label": "Taller Azul", "excerpt": first},
        ]})
        passages, unresolved = locate_passages([(0, source.text, data)])
        self.assertEqual(unresolved, 2)
        offers, fragments = parse_offers(source, self.fields, "es", passages, [], [])
        self.assertEqual([item["quotation_label"] for item in offers], ["Taller Rojo", "Taller Azul"])
        self.assertEqual(fragments, [])

    def test_fallback_does_not_treat_missing_rating_as_known(self):
        source = self.source("De Northwind we received 800 kVA for USD 82,000. Separately, Blue Harbor offers "
                             "900 kW PRP for EUR 96,000, with warranty not specified.")
        offers, fragments = parse_offers(source, self.fields, "en", prose_passages(source.text), [], [])
        self.assertEqual([item["quotation_label"] for item in offers], ["Northwind", "Blue Harbor"])
        self.assertEqual(offers[0]["facts"][0]["value"]["rating"], "UNKNOWN")
        self.assertEqual(offers[1]["facts"][3]["missing_kind"], "EXPLICIT_UNKNOWN")
        self.assertEqual(fragments, [])

    def test_operating_rating_is_not_a_currency_prefix(self):
        source = self.source("A: 1.200 kW COP 185.000 USD, entrega 21 días.")
        offers, fragments = parse_offers(source, self.fields, "es", anchored_passages(source.text), [], [])
        self.assertEqual(fragments, [])
        self.assertEqual(offers[0]["facts"][1]["value"], {"amount": "185000", "currency": "USD"})

    def test_capacity_only_setup_still_captures_commercial_facts(self):
        requirements = RuleSet(fields=[self.fields["capacity"]], rules=[], preferences=[])
        completed = with_quotation_fields(requirements)
        self.assertEqual(completed.rules, requirements.rules)
        self.assertEqual(completed.preferences, requirements.preferences)
        self.assertEqual(with_quotation_fields(completed), completed)
        fields = {field.key: field for field in completed.fields}
        self.assertEqual(fields["delivery_days"].unit, "days")
        self.assertEqual(fields["warranty_months"].unit, "months")
        source = self.source(
            "A: 1.200 kW COP, USD 185.000, entrega en 21 días, garantía de 12 meses.\n"
            "B: 1.500 kVA PRP, USD 160.000, entrega en 14 días."
        )
        offers, _ = parse_offers(source, fields, "es", anchored_passages(source.text), [], [])
        a, b = [{fact["field"]: fact for fact in offer["facts"]} for offer in offers]
        self.assertEqual(a["price"]["value"], {"amount": "185000", "currency": "USD"})
        self.assertEqual([a["delivery_days"]["value"], b["delivery_days"]["value"]], [21, 14])
        self.assertEqual(a["warranty_months"]["value"], 12)
        self.assertIsNone(b["warranty_months"]["value"])

    def test_numeric_details_use_the_declared_unit_from_the_original_wording(self):
        for explicit_unit in (None, "GB"):
            field = FieldDefinition(key="memory", label="Memoria RAM (GB)", type="integer",
                                    unit=explicit_unit, report_if_missing=True)
            self.assertEqual(hinted_value(field, "16 GB de memoria RAM", "es"), 16)
            self.assertEqual(hinted_value(field, "16gb de memoria RAM", "es"), 16)
            self.assertIsNone(hinted_value(field, "16 MB de memoria RAM", "es"))
            self.assertIsNone(hinted_value(field, "16 GB o 32 GB de memoria RAM", "es"))

    def test_additional_details_do_not_repeat_values_in_the_standard_facts(self):
        source = self.source("A: USD 185.000, entrega 21 días, instalación en sitio, garantía no indicada.")
        offers, _ = parse_offers(source, self.fields, "es", anchored_passages(source.text), [], [])
        delivery = source.text.index("entrega")
        install = source.text.index("instalación")
        warranty = source.text.index("garantía")
        offers[0]["additional_details"] = [
            {"label": "Plazo de envío", "value": "21 días", "evidence": proof(source, delivery, install - 2)},
            {"label": "Instalación", "value": "en sitio", "evidence": proof(source, install, warranty - 2)},
            {"label": "Garantía", "value": "no indicada", "evidence": proof(source, warranty, len(source.text) - 1)},
        ]
        omit_repeated_details(offers[0])
        self.assertEqual([item["label"] for item in offers[0]["additional_details"]], ["Instalación"])

    def test_an_additional_note_does_not_make_an_unpriced_placeholder_reviewable(self):
        source = self.source("Oferta Delta: USD 185.000.\nOferta Sigma: El proveedor remitirá una propuesta.")
        passages = anchored_passages(source.text)
        start = source.text.index("El proveedor")
        note = {"label": "Estado", "value": "remitirá una propuesta", "evidence": proof(source, start, len(source.text))}
        offers, unresolved = parse_offers(source, self.fields, "es", passages, [], [],
                                          details_by_offer={passages[1][1]: [note]})
        self.assertEqual([item["quotation_label"] for item in offers], ["Oferta Delta"])
        self.assertEqual([item["label"] for item in unresolved], ["Oferta Sigma"])
