# MVP API contract

The browser calls same-origin `/api/*`. The frontend server maps approved routes to backend `/v1/*`. The fixed-target proxy supplies its server-only credential and preserves session cookies; clients cannot select an upstream URL. See [security requirements](security.md) for trust and header rules.

The implementation must generate OpenAPI from validated request/response models. This document defines the required behavior; it is not a generated or runtime-verified API specification. The compact schemas under [contracts](../contracts/README.md) validate selected domain payloads, not every endpoint.

## Common rules

All application routes require the sole active owner session. Public exceptions are the session bootstrap and login operations, which still require the trusted proxy path. Internal liveness is separate and exposes no configuration or user data.

Use JSON with UTF-8, ISO-8601 UTC timestamps and opaque server-generated identifiers. Monetary amounts and rates are decimal strings. Reject unknown mutation fields and case relationships that do not match. List endpoints are paginated with opaque cursors and at most 100 items; do not return entire files or conversation history in a case list.

Every state-changing browser request requires an exact allowed `Origin` and valid `X-CSRF-Token`, including login. All authenticated responses are `Cache-Control: no-store`. The proxy forwards only approved headers, strips inbound proxy credentials and overwrites them with its configured secret. Do not expose tokens in URLs or use browser local storage for authentication.

Business creation/action endpoints accept `Idempotency-Key`, scoped to owner, method, route and a canonical payload hash. Store the result with the business transaction. Replaying the same request returns the original status and resource reference; reusing a key with another payload returns 409. Keep keys for at least 24 hours and provide durable uniqueness constraints for confirmations and other irreversible domain transitions. Authentication and logout use their own session semantics, not stored password-bearing request bodies.

Mutable resources return an ETag. Updates, confirmations, duplicate decisions and finalization require `If-Match`; missing preconditions return 428 and stale versions return 412. Reauthenticate and validate scope first, then resolve an existing idempotent result before rejecting a replay solely because its original resource version advanced. A browser tab never silently overwrites another tab's work.

Asynchronous acceptance returns 202 only after a durable job exists, with `{run_id, state, resource_id, status_url}`. Synchronous resource creation returns 201. Errors use problem details with `type`, `title`, `status`, `detail`, `code`, `request_id`, optional `run_id` and field errors; never stack traces, raw provider responses or credentials.

## Login and session

| Method and backend path | Request / response |
|---|---|
| `GET /v1/auth/session` | Anonymous: `{authenticated:false, csrf_token}` plus a 10-minute preauth cookie. Authenticated: `{authenticated:true, owner:{id,username}, csrf_token, expires_at}`. |
| `POST /v1/auth/login` | JSON `{username,password}`, valid preauth cookie/token and Origin. 200 returns the authenticated session shape, destroys preauth and creates a fresh session. Generic 401 on invalid credentials. |
| `POST /v1/auth/logout` | Requires session and CSRF. Revokes the session record, expires its cookie, returns 204. |
| `POST /v1/auth/activity` | Authenticated, Origin/CSRF protected, at most once per minute. Records actual keyboard/pointer interaction for the idle timer; returns 204. Never extends the absolute lifetime. |

HTTPS cookies are `__Host-pi_session` and `__Host-pi_preauth`, with HttpOnly, Secure, SameSite=Lax, Path=/ and no Domain. Explicit loopback-only development uses `pi_session_dev` and `pi_preauth_dev` without Secure. The normal session has a 30-minute idle limit and eight-hour absolute limit. Passive timeline polling never renews activity; the frontend uses the activity endpoint only following real user interaction. Login revokes the preceding authenticated session. Throttling returns 429 with Retry-After; Origin/CSRF rejection returns 403. Bootstrap and reset are trusted local CLI operations; there is no registration or web recovery endpoint.

## Cases, requirements and sources

| Method and backend path | Contract |
|---|---|
| `GET /v1/cases` | Paginated summaries with title, current version and latest analysis state. |
| `POST /v1/cases` | `{title,description,comparison_currency}` → 201 case. No mandatory rules are invented. |
| `GET /v1/cases/{id}` | Current case, active schema/rule revisions and paginated resource links. |
| `PATCH /v1/cases/{id}` | Version-checked title/description/archive changes. Archiving does not delete evidence. |
| `POST /v1/cases/{id}/requirements` | `{fields,rules,preferences,reason}` → 201 immutable validated schema/rule revision. Marks previous analyses outdated. |
| `POST /v1/cases/{id}/sources/text` | `{label,text,input_kind:MANUAL_TEXT}` → 202 preserved source and extraction run. Pasted email uses this route. |
| `POST /v1/cases/{id}/sources/form` | `{label,fields,note,request_assistance?:boolean}` → 201 source and reviewable proposal by default, or 202 when `request_assistance:true`. |
| `POST /v1/cases/{id}/sources/upload` | One multipart file plus label; at most 3 MiB file and 4 MiB request → 202 quarantined source and run. |
| `GET /v1/sources/{id}` | Metadata, revisions, scan state, escaped extracted text through bounded chunks, coverage and run references. |
| `GET /v1/sources/{id}/pages/{page}` | Authorized bounded raster derivative only after security checks, fixed image content type; no arbitrary path or original file embedding. |

The case representation links its paginated sources, quotations, duplicate candidates, analyses and reports. Requirements include typed field definitions and only supported operators. A structured form is still a preserved source; provenance distinguishes owner input from extracted document facts.

## Assistant, review and quotations

| Method and backend path | Contract |
|---|---|
| `POST /v1/cases/{id}/assistant` | `{action,message,source_ids,proposal_id?,analysis_id?}` → 202. Allowed actions: `ORGANIZE`, `REVISE`, `ASK`, `DRAFT_QUESTIONS`, `PROPOSE_REQUIREMENTS`. Backend builds context from authorized stored sources. |
| `GET /v1/proposals/{id}` | Immutable draft content, schema validation, evidence, findings and active-revision indicator. |
| `POST /v1/proposals/{id}/revisions` | `{mode:MANUAL,changes,reason}` → 201 revision; `{mode:ASSISTED,instruction}` → 202 revision run. Requires current version; previous revision remains preserved. |
| `POST /v1/proposals/{id}/confirm` | `{reviewed_evidence_ids,acknowledged_findings,reason?}` → 201 confirmed quotation revision, or confirmed requirements revision for a requirements proposal. Never accept a model-supplied confirmation flag. |
| `GET /v1/quotes/{id}` | Quote identity, current confirmed revision and revision history references. |
| `POST /v1/quotes/{id}/revisions` | `{changes,reason}` → 201 new proposal for review. Does not rewrite the previous confirmed revision. |
| `POST /v1/cases/{id}/duplicate-decisions` | `{quote_revision_id,canonical_quote_revision_id,decision:CONFIRM|REJECT,reason}` → 201 decision. Reject cycles, same-ID pairs and cross-case references. |

An extraction proposal contains `facts[{field,status,value,evidence_refs,reason}]` and an evidence collection. `KNOWN` needs a type-correct value and valid evidence or a declared owner assertion; `UNKNOWN` has null value and reason; `CONFLICT` preserves competing readings for review. Validation against the published case schema is required in addition to the general JSON Schema. The AI response cannot choose privileged fields such as owner ID, confirmation time or trusted scan verdict.

Assistant answers contain a plain-text answer, citations and optional proposed changes, never executable HTML or tool calls. Persist the conversation's bounded messages and version; summarize older content only as an untrusted aid, retaining original records. Record which sources and pages were actually used. Proposal confirmation may preserve unknown fields; the later engine then returns UNKNOWN where a required fact is unresolved.

## FX, analysis and report

| Method and backend path | Contract |
|---|---|
| `POST /v1/cases/{id}/fx-snapshots` | PROVIDED/MANUAL: `{mode,base_currency,quote_currency,rate,effective_date,source_note}` → 201. EXTERNAL: `{mode:EXTERNAL,provider:ECB,base_currency:EUR,quote_currency:USD}` → 202 retrieval run. |
| `GET /v1/fx-snapshots/{id}` | Immutable rate, direction, provenance, publication/retrieval dates and validation status. |
| `POST /v1/cases/{id}/analyses` | `{quote_revision_ids,requirements_revision_id,fx_snapshot_ids?,fx_snapshot_id?,fx_policy?,duplicate_decision_ids}` → 202 frozen-input analysis or `{state:"RATE_PENDING",run_id,fx_snapshot_ids}` while an official rate is retrieved. Reject unconfirmed facts, foreign snapshots and duplicate currency pairs. |
| `GET /v1/analyses/{id}` | Status or immutable results: rule outcomes, comparable prices, findings, evidence, exclusions and preliminary recommendation. |
| `POST /v1/analyses/{id}/reports` | Create a deterministic draft report snapshot → 201. Optional AI wording is a separate assistant action and cannot alter numerical results. |

Comparison supports direct conversions and two-leg crosses using one frozen snapshot per pair. It accepts the legacy singular ID or an array of up to three IDs. The automatic policy prefers the selected snapshots and unambiguous source rates. The provided policy disallows market input and the market policy uses only officially retrieved snapshots. If retrieval is pending, poll the run, add its snapshot ID to the IDs returned with the pending response, and resubmit with a new idempotency key. Retry each unchanged POST with its original key. A conversion is rounded only after both legs, and amounts already in the comparison currency require no snapshot.
| `GET /v1/reports/{id}` | Report content, source analysis, revision and finalization state. |
| `POST /v1/reports/{id}/finalize` | `{acknowledged_findings,owner_note?}` with current ETag → immutable finalized revision. The single owner may finalize it. |
| `GET /v1/reports/{id}/export?format=json` | Download authorized immutable snapshot as JSON or Markdown. Optional CSV requires formula neutralization. |

The provided fictional rate permits null effective date with an explicit missing-date label. Manual mode requires a date and source note. External mode uses the published date and never substitutes a fallback silently. Amounts follow [the decimal policy](../docs/human/evaluation.md). Reports never initiate supplier communication or purchase execution.

## Runs, audit and status

| Method and backend path | Contract |
|---|---|
| `GET /v1/runs/{id}` | State, current stage, attempts, coverage, safe error, allowed actions and result reference. |
| `GET /v1/runs/{id}/events?after_sequence=0` | Ordered bounded event page; poll every two seconds while active and back off when idle. |
| `POST /v1/runs/{id}/retry` | Eligible FAILED run only; preserve checkpoints, explain uncertain provider charge when relevant, then 202. No malware bypass. |
| `POST /v1/runs/{id}/cancel` | Atomically record cancellation and invalidate the generation; returns current cancelled/accepted state. |
| `GET /v1/cases/{id}/audit` | Paginated business actions with actor, time, resource revisions, reason and safe correlation IDs. |
| `GET /v1/system/status` | Authenticated summary: database/worker/scanner/parser/provider configuration and last safe error. No secrets or raw documents. |

Only persist meaningful audit actions: source receipt, review edits/confirmation, requirements changes, duplicate decisions, FX selection, analysis/report finalization, retries/cancellations and authentication events. Audit writes accompanying business mutations belong to the same database transaction. Runtime logs support debugging; they do not replace this history.
