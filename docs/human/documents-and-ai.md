# Documents and the AI assistant

This chapter defines the intended MVP behavior. The package contains specifications and reference data; successful live extraction, OCR and vision must be demonstrated during implementation.

## One workflow, several ways to provide information

The owner opens a case, supplies information, reviews the proposed facts and confirms a quotation revision. A case can contain several sources and quotations. A document can support several quotations, and a quotation can cite several documents.

| Input | What the system preserves | How it becomes usable |
|---|---|---|
| Structured form | Original field values and the owner's identity | Validation followed by an explicit confirmation |
| Pasted text or email | Exact supplied text and a source revision | The assistant proposes structured fields; the owner corrects and confirms |
| PDF or TXT | Original file bytes and a cryptographic content hash | Scan, isolated parsing, extraction, review |
| PNG or JPEG | Original image, hash and controlled raster derivative | Scan, OCR, optional vision, review |

Pasting an email is manual input. The MVP does not connect to an inbox, fetch attachments from links or send messages. Unsupported formats, archives and encrypted PDFs receive an actionable rejection. There is no automatic online document conversion service.

One upload accepts one file of at most 3 MiB, within a 4 MiB request limit. The parser accepts at most 20 PDF pages and 25 megapixels per decoded image, with a 60-second job limit. These are product limits, visible before upload; changing them requires matching proxy, storage, parser and provider limits. PDF export and large-file uploads are future extensions.

## What happens to a file

```mermaid
flowchart TD
    A[Source received] --> B{Binary file?}
    B -->|Yes| C[Quarantine and virus scan]
    B -->|No| F[Preserve manual input]
    C --> D{Safe to process?}
    D -->|No| E[Blocked with reason]
    D -->|Yes| G[Isolated text and page extraction]
    G --> H{Text sufficient?}
    H -->|No| I[OCR and selected page vision]
    H -->|Yes| J[Structured AI proposal]
    I --> J
    F --> J
    J --> K[Evidence and schema checks]
    K --> L[Owner reviews and confirms]
```

The timeline displays real persisted stage events: waiting, running, completed, failed, skipped or awaiting review. It shows why OCR or vision was used and why a stage was skipped. It does not animate a fictitious completion percentage.

Antivirus runs before a binary is parsed, rendered or sent to a model. Scanner timeout, unavailable signatures or a stale signature database blocks processing. An infected file stays quarantined. A pasted text source explicitly records antivirus as not applicable. Antivirus does not prove a document is truthful or free from malicious instructions.

The offline parser receives only the current job's approved input. It has no network, provider credentials, database credentials or container-control socket. It reads one active input from a read-only spool and writes bounded text and raster outputs to a separate spool; pending jobs remain private. The worker copies outputs into its private storage and checks the copied types, sizes, hashes and job identity before using them.

## OCR and vision work together

Text PDFs are parsed first. Scanned pages are rasterized and processed with local OCR. Tesseract provides printed-text recognition and language models; image quality and language selection remain implementation concerns. [Tesseract documentation](https://tesseract-ocr.github.io/tessdoc/)

The first supported languages are English and Spanish. The system preserves page order, source hash, extraction method and available bounding boxes. It does not turn an unreadable field into an inferred value.

Vision handles selected pages with unclear tables, poor OCR or conflicting readings. The owner may also request vision for a specific page. The backend sends only the needed sanitized raster, never an arbitrary source URL. Text and vision results are preserved separately when they disagree. A review card can therefore show “OCR: 1200; vision: 1700” and require the owner to inspect the page.

Defaults limit a vision request to three pages. Larger eligible documents are processed in bounded batches, subject to an explicit per-run budget. The UI explains the pages analyzed and those requiring further work. It never implies that omitted pages were checked.

## The assistant's complete MVP responsibilities

The assistant supports four actions through one case-level panel:

1. **Organize information.** Turn pasted text, a rough note or a form description into a proposed quotation or requirement set.
2. **Explain and improve a proposal.** Answer questions using the case's allowed evidence, explain missing information and propose a revised draft in response to the owner's instruction.
3. **Extract from documents.** Propose typed facts from text, OCR and vision, with citations to the relevant source locations.
4. **Draft clarification questions.** Prepare an editable, unsent message about unresolved facts, such as a missing COP capacity declaration or warranty period.

For example, “Make this email clearer” may improve wording, units and structure. It cannot invent the delivery period, warranty or supplier commitment. “Add a minimum 24-month warranty requirement” creates a requirement proposal for confirmation; a document containing the same words cannot change the rules.

The assistant returns an answer plus an optional structured proposal. It never directly changes confirmed facts, published rules, duplicate decisions, FX selections or final reports. Server-side code validates every proposed field. The owner can reject, edit or confirm it. Manual entry remains available when the provider is unavailable, and the UI labels that route accurately.

## Evidence is part of every result

A field contains its typed value or an explicit unknown, its origin and evidence references. Text evidence includes a source revision, content hash, Unicode-codepoint start/end offsets and an exact excerpt. Image evidence includes the source revision, page number, derivative hash and region when available. An owner-entered correction is recorded as an owner assertion with the previous value and reason; it must not masquerade as a source quotation.

The backend verifies that references exist in the current case, offsets select the stated excerpt and image pages exist. A valid reference proves what the supplied source says, not the commercial truth or authenticity of that source. Unverifiable model citations become findings and cannot establish a known fact.

No model confidence percentage is presented as a guarantee. The UI uses concrete states: extracted, conflicting, unsupported, unknown and confirmed by owner.

## Real provider integration and honest demonstration

The implementation must include one working server-side text-and-vision adapter, configured through operator-managed endpoint, model names and credentials. Its capability configuration records structured-JSON support, image input support, context limit, timeout and provider-specific request/response mapping. The application does not assume that every model implements the same API.

The selected adapter uses a documented HTTPS JSON transport with messages, structured output and inline image data, or a provider SDK behind the same internal interface. Endpoint changes are deployment configuration, never document content or browser input. Redirects, arbitrary URL fetching, remote images and model tool execution are disabled. Unit-test adapters are separate and show `SYNTHETIC` mode; production configuration refuses them.

Implement `extract`, `revise_proposal`, `answer_with_evidence` and `interpret_pages` behind typed interfaces. Save model identifier, prompt version, input fingerprint, operation, token usage when supplied, duration and validation outcome. Keep content in protected application storage, not logs. Do not store hidden reasoning traces.

Bound the input, output tokens, concurrent calls and per-run requests. Reserve the estimated budget before each call; reconcile supplied usage afterwards. A timeout can leave provider billing uncertain, so it does not automatically erase the reservation or justify unlimited retries. Missing credentials are an explicit live-integration blocker, not a reason to report a fixture test as a successful model call.

## Defending the workflow from malicious content

Source text and images may contain instructions intended to redirect a model. The design separates trusted application instructions from source data, validates model outputs and requires owner confirmation for consequential changes. OWASP describes these as complementary defenses; no prompt alone establishes an absolute boundary. [OWASP prompt injection guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)

The stronger boundary is the application's limited capability: model responses cannot execute commands, retrieve URLs, access unrelated cases, change permissions or send messages. Suspicious material is flagged and rendered as escaped text. Detection is useful evidence, not proof that undetected content is safe.

For recovery rules and exact state transitions, see [the pipeline specification](../../specs/pipeline.md). For the comparison engine, see [evaluation](evaluation.md).
