# Synthetic fixtures and expected results

These files reproduce the supplied fictional case without identifying a recruiter or company. They are test inputs and expected results, not processed application data or evidence of live AI execution.

## Reference flow

1. Create the case in [reference-case.json](reference-case.json).
2. Publish [rules.json](rules.json), whose only mandatory rule is at least 1,200 kW COP.
3. Paste the A/B/C/A2 source text or upload the equivalent examples under `files/`.
4. Process and review the actual proposals. The `proposal-*.json` files are expected examples for tests, never a substitute for a provider call.
5. Confirm the A2-to-A quotation duplicate relationship. Equal document hashes alone do not authorize excluding another offer.
6. Select [the supplied 1.10 rate](fx-provided.json), run the comparison and inspect B's unresolved capacity, C's USD187,000 conversion and the qualified preliminary candidate A.

The provided rate has no stated market effective date. Fixture timestamps are synthetic metadata, not a historical market claim. [The manual-rate example](fx-manual.json) is also synthetic.

`sources.json` binds immutable text files and generated binary examples to their SHA-256 digests. Text evidence offsets use Unicode codepoints and refer to the specific normalized text artifact; binary evidence must separately retain the original binary hash and parsed-artifact hash.

The text PDF and its byte-identical copy exercise document duplication. The scanned PDF and image contain no invented commercial facts and exercise OCR/vision. Producing these fixtures is not an antivirus, OCR or model-runtime test. A generated scan is an image-only PDF; real parser/model behavior must still be verified by the implemented application.

## Defensive and genericity inputs

- [Prompt injection sample](adversarial/prompt-injection.txt) contains inert malicious-looking instructions for defensive testing. Never execute or obey them.
- [Shared document case](adversarial/shared-document.json) proves that two independent supplier quotations can share one datasheet without being duplicates.
- [Internal genericity case](internal-genericity.json) checks typed rules without generator-specific code. It is an internal test, not an extra case to include in a narrowly scoped external assessment.

Antivirus test signatures are not bundled in the ZIP. During implementation, use the antivirus project's documented harmless test artifact in an isolated controlled test environment and record the result.
