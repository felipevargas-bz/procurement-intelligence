"""Check selected domain schemas/examples, not runtime API behavior."""
from __future__ import annotations
import json
from decimal import Decimal
from pathlib import Path
try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError as exc:
    raise SystemExit("Install contracts/requirements-validation.txt in an isolated environment first.") from exc

ROOT = Path(__file__).resolve().parents[1]
schema = json.loads((ROOT / "contracts/domain.schema.json").read_text())
Draft202012Validator.check_schema(schema)
examples = json.loads((ROOT / "fixtures/contract-examples.json").read_text())["examples"]
errors = []
for item in examples:
    instance = json.loads((ROOT / item["path"]).read_text())
    selected = {"$schema": schema["$schema"], "$defs": schema["$defs"], "$ref": "#/$defs/" + item["definition"]}
    for error in Draft202012Validator(selected, format_checker=FormatChecker()).iter_errors(instance):
        errors.append(item["path"] + ": " + error.message)
    if item["definition"] == "FxSnapshot":
        rate = Decimal(instance["rate"])
        if not rate.is_finite() or rate <= 0 or len(rate.as_tuple().digits) > 18:
            errors.append(item["path"] + ": invalid rate precision or sign")
        if instance["base_currency"] == instance["quote_currency"]:
            errors.append(item["path"] + ": redundant identical currency pair")
print(json.dumps({"ok": not errors, "schema_definitions": len(schema["$defs"]),
                  "examples": len(examples), "errors": errors,
                  "application_verification": "NOT_PERFORMED_BY_THIS_SCRIPT"}, indent=2))
raise SystemExit(0 if not errors else 1)
