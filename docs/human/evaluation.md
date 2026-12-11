# Rules, duplicates, exchange rates and reports

The application separates three questions: what was stated, whether it satisfies the requirements, and which acceptable option the owner prefers. AI helps organize and explain information. Deterministic code calculates compliance and money.

## Configure a case without changing application code

A case has a versioned field schema, a versioned requirement set and a comparison currency. Supported field types are text, integer, decimal, Boolean, enum, money and rated capacity. A rated capacity preserves its numeric amount, unit and operating basis together; for example `1200`, `kW`, `COP`.

The supported rule operators are `eq`, `gte`, `lte`, `in`, `exists` and `rated_capacity_at_least`. The backend validates operand types, enum values and units before publishing a requirement revision. It does not accept executable expressions, scripts or arbitrary formulas.

Each rule is marked mandatory or informational. Price and delivery may be displayed as preferences without becoming mandatory constraints. A case with no mandatory requirements is labeled “No mandatory requirements configured”; it cannot suggest that meaningful technical compliance has been established.

| Result | Meaning |
|---|---|
| `PASS` | A supported comparison proves the mandatory condition is met |
| `FAIL` | A supported comparison proves it is not met |
| `UNKNOWN` | Required evidence is missing, conflicting or not comparable |
| `NOT_APPLICABLE` | An explicitly configured applicability condition excludes the rule; never a substitute for missing data |

The initial MVP does not implement arbitrary applicability expressions. `NOT_APPLICABLE` is reserved for explicit, typed applicability supported by a later schema revision; standard mandatory rules use PASS, FAIL or UNKNOWN. `exists` passes when a confirmed, nonempty known value is available; missing or conflicting evidence returns UNKNOWN. An explicit negative commercial fact should instead be represented as a typed value and evaluated with an appropriate rule. A mandatory FAIL makes the quotation noncompliant; otherwise any mandatory UNKNOWN means clarification required; otherwise it is compliant with the configured rules. Informational findings do not silently become rejection criteria.

Changes to the requirements or confirmed facts create new revisions. Previous analyses remain reproducible and visibly outdated relative to the current case. The owner can select an old report without confusing it with the latest analysis.

## The reference case

The only mandatory requirement in the supplied example is **at least 1,200 kW COP**.

| Offer | Stated capacity | Stated price | Delivery | Warranty | Technical result |
|---|---|---|---|---|---|
| A | 1,200 kW COP | USD 185,000 | 21 days | 12 months | PASS |
| B | 1,500 kVA PRP | USD 160,000 | 14 days | Unknown | UNKNOWN |
| C | 1,250 kW COP | EUR 170,000 | 35 days | Unknown | PASS |
| A2 | Same quotation as A | Same as A | Same as A | Same as A | Confirmed duplicate |

B does not establish the requested capacity. The system must not invent a power factor or treat PRP and COP as equivalent. B's price may be shown, but it is not ranked as an acceptable cheaper alternative until the missing capacity evidence is resolved.

No budget ceiling, delivery deadline or minimum warranty was supplied. Missing warranties are findings. Neither a 35-day delivery nor a missing warranty causes automatic rejection under this requirement set.

With the supplied **1 EUR = 1.10 USD**, C costs **USD 187,000**. A is USD 2,000 cheaper and 14 days earlier than C. It is a preliminary candidate among those two comparable quotations. The report keeps B unresolved and does not claim a final award.

## Two different kinds of duplication

Byte-identical files share a content hash. This permits reuse of a clean parsing artifact when the scan policy and parser version still match. It does not prove that two commercial quotations are the same. Different suppliers may attach the same manufacturer's datasheet.

Quotation duplication is a separate relationship. Matching supplier, quotation reference and normalized facts can generate a candidate. The owner confirms or rejects that candidate, with a reason. A confirmed duplicate links to a canonical quotation and is excluded from unique-offer counts; its original source and decision history remain available. Reject cycles and cross-case links. Changing a quote's commercial facts invalidates any duplicate decision that depended on the old revision.

A2 is a confirmed copy of A in the reference scenario. A shared-datasheet test must instead retain both supplier quotations. A changed quote with the same file name is a new revision, not an exact duplicate.

## The user chooses the exchange-rate basis

| Mode | Required record | Behavior |
|---|---|---|
| Supplied | Rate, pair, exercise/source label | Reproduce the reference comparison |
| Manual | Rate, pair, owner-entered effective date and source note | Use the value entered by the owner |
| External reference | Rate, pair, publication date, retrieval time and source response hash | Retrieve a supported rate and let the owner select it |

The first real adapter retrieves EUR-based reference data from the ECB's official XML feed and supports the EUR/USD pair. ECB reference rates are informational and use EUR as the base; the application labels their publication date and does not describe them as executable supplier prices. [ECB reference-rate documentation](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)

The supplied fictional rate has no stated market date. Its `effective_date` is null and the UI says “Reference date not supplied”; do not invent a date. Manual rates require the owner to supply a date. External rates use the publication date returned by the source.

USD, EUR and COP are supported currencies. A comparison can use a direct rate or cross EUR/USD and USD/COP through USD. The source snapshots and the resulting cross are frozen with the comparison. The real-rate option uses the ECB EUR/USD reference and Colombia's official TRM. The fictional generator exercise supplies EUR/USD 1.10 and requires an explicitly supplied fictional USD/COP anchor when the selected prices require it.

Fetch a fixed allowlisted HTTPS URL with a bounded response, disabled XML external entities and a timeout. Preserve the publication date, including weekends when the latest publication may precede the retrieval date. Never silently replace a requested external rate with the sample value. An outage leaves existing frozen snapshots usable and offers an explicit manual selection.

Use decimal strings at API boundaries and `Decimal` arithmetic. A snapshot states `base_currency`, `quote_currency` and `rate`, where `amount_quote = amount_base × rate`. An inverse conversion is derived explicitly from that same snapshot and records the direction; do not mix dates or providers. The first MVP supports one direct or inverse pair per analysis, avoiding hidden multi-hop conversions. Same-currency amounts need no conversion.

Use precision 64 during arithmetic, accept monetary inputs with at most 18 significant digits and two fractional digits, and rates with at most 18 significant digits and eight fractional digits. Reject nonfinite, nonpositive rates and overflow. Round converted USD, EUR and COP amounts once at the end to two decimal places using `ROUND_HALF_UP`. Preserve the unrounded decimal result and rounding policy version. Domain tests establish these limits; browser floating-point calculations are presentation-only.

## Reports and questions

An analysis freezes confirmed quote revisions, requirement revision, duplicate decisions, FX snapshot and engine version. It produces a comparison table, per-rule explanation, evidence links, unresolved issues and a preliminary recommendation when supported. A missing conversion makes price comparison unavailable without falsifying technical compliance.

The same owner reviews and finalizes the report; no second account is required. Finalization freezes a report revision, not a purchase authorization. Later corrections create a new analysis and report. Export JSON and Markdown from that immutable snapshot. CSV is optional and must neutralize spreadsheet formula prefixes. PDF generation is later scope.

Supplier-question drafts cite the relevant missing or conflicting facts and remain unsent. The assistant can improve wording, but the deterministic issues list remains authoritative. A provider outage does not prevent downloading the deterministic report or its plain clarification checklist.
