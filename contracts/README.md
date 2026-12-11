# Small domain contracts

[domain.schema.json](domain.schema.json) uses JSON Schema 2020-12 for the reusable extraction proposal, typed rule set and exchange-rate snapshot. It deliberately covers the risky boundaries rather than duplicating every future database model. The [API specification](../specs/api.md) defines endpoint behavior; the implemented FastAPI application must generate its actual OpenAPI document from validated request/response models.

JSON Schema checks structure. The application must additionally check case field types, source existence and revision/hash, text offsets, image regions, rule unit compatibility, mandatory/optional semantics and relationship integrity. A syntactically valid model response is not evidence that its facts are true.

## Semantic validation beyond JSON Schema

| Operator | Allowed comparison and missing-value behavior |
|---|---|
| `eq` | Compare values of the same declared scalar type; money additionally needs an explicit compatible currency basis. Do not coerce text into numbers. |
| `gte`, `lte` | Integer/decimal values with compatible declared units, or money in an explicit comparable currency basis. Use the dedicated operator for rated capacity. |
| `in` | A scalar value and a nonempty list of values with the same declared type; validate enum membership before publication. |
| `exists` | A known, present value passes. Numeric zero and Boolean false are present values. Missing, blank or conflicting evidence is UNKNOWN. |
| `rated_capacity_at_least` | Compare the amount only when the unit and operating rating match the rule. Both are configurable; the reference fixture selects kW/COP. A mismatch is UNKNOWN, not an inferred conversion. |

All operators return UNKNOWN when required evidence is unresolved. Only an explicit supported comparison returns FAIL. Reject nonfinite numbers, excessive precision and incompatible field/operator combinations. Money has at most 18 significant digits and two fractional digits; FX rates have at most 18 significant digits and eight fractional digits. The structural regex does not enforce every significant-digit condition, so domain validation must do so.

Evidence text offsets address the exact normalized text artifact and carry its hash in addition to the original source hash. An image region uses normalized coordinates whose rectangle must remain inside the selected page. Identical UUID shape or a valid hash format does not prove the referenced object belongs to the current case. A model cannot self-declare an owner correction; the backend adds that origin only after an authenticated manual action.

Examples under [fixtures](../fixtures/README.md) are synthetic expected inputs, not runtime events. `fixtures/contract-examples.json` maps examples to schema definitions. Production identifiers are server-generated opaque IDs; fixture IDs are stable readable labels.

## Optional schema validation

Install the separately pinned validation dependency in an isolated environment, then run:

```bash
python -m pip install -r contracts/requirements-validation.txt
python scripts/validate_contracts.py
```

Application packages and scanner/model services are not installed by these commands. The independent standard-library package checker validates hashes, source spans, task references and the numeric reference oracle; it does not replace schema validation or application tests.
