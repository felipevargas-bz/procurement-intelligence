# Durable document and AI pipeline

This is the implementation contract for one PostgreSQL-backed worker and one offline parser. These controls are designed, not yet verified in a running application.

## Durable records

Use PostgreSQL records for sources and immutable source revisions, runs, stage attempts, events, artifacts, proposals and revisions, confirmed quotation revisions, evidence, duplicate decisions, FX snapshots, analyses, reports, audit events and provider-call budget reservations. Every relationship must belong to the same case. All identifiers are generated server-side.

A run stores `kind`, `case_id`, optional `source_id`, `state`, `generation`, `lease_owner`, `lease_expires_at`, `attempt_count`, `next_attempt_at`, `cancel_requested_at`, `input_fingerprint`, `result_ref` and safe error details. Stage attempts add stage name, input fingerprint, processor version, output reference/hash, started/completed timestamps and an attempt number. Events have a monotonically increasing sequence within their run.

Source kinds are `FORM`, `MANUAL_TEXT` and `FILE`. Raw source content is immutable. A correction creates a revision and retains its author and reason. Facts use `KNOWN`, `UNKNOWN` or `CONFLICT`; unknown values are null, not fabricated zeroes or empty known strings.

## State contract

```mermaid
stateDiagram-v2
    [*] --> QUEUED
    QUEUED --> RUNNING: claim
    RUNNING --> WAITING_RETRY: transient failure
    WAITING_RETRY --> QUEUED: backoff elapsed
    RUNNING --> WAITING_REVIEW: proposal ready
    WAITING_REVIEW --> QUEUED: requested revision
    WAITING_REVIEW --> SUCCEEDED: owner confirms
    RUNNING --> SUCCEEDED: non-review job complete
    RUNNING --> FAILED: permanent failure or limit
    RUNNING --> QUARANTINED: unsafe file
    FAILED --> QUEUED: explicit eligible retry
    QUEUED --> CANCELLED: owner cancels
    RUNNING --> CANCELLED: cancellation observed
    WAITING_REVIEW --> CANCELLED: owner abandons
```

Cancellation is also allowed from `WAITING_RETRY`. `SUCCEEDED`, `CANCELLED` and `QUARANTINED` are terminal; a policy-driven rescan is a new run, not a UI bypass. An infected source cannot become usable through ordinary retry. Stage states are separate: `PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`, `SKIPPED`, `NOT_APPLICABLE`.

A manual or assisted revision reuses the capture run's history and increments its generation. It creates a new immutable proposal revision and supersedes the active proposal pointer. Old results cannot overwrite the new generation. Only the latest proposal can be confirmed. A standalone question-answer operation completes without creating a confirmed quotation.

## Stages and reuse

| Stage | Durable output | Reuse requirement |
|---|---|---|
| Receive | Original bytes/text, hash, source revision, run | Same idempotent request |
| Scan | Verdict, scanner/signature version and time | Signatures no older than 24 hours, current scan policy and exact bytes |
| Parse | Page map, native text, bounded raster artifacts | Source hash plus parser/configuration version |
| OCR | Text, page/region mapping, language and coverage | Raster hash plus OCR version/language |
| Vision | Per-page proposed readings and conflicts | Image hash, selected model, prompt and schema version |
| Extract | Typed proposal with evidence candidates | Complete input/context fingerprint and extraction version |
| Validate | Schema result, verified references, findings | Proposal revision plus validation version |
| Review | Owner-confirmed quotation revision | Explicit confirmation of the active revision |

Manual sources skip scan, parse and OCR with explicit reasons. A direct validated form can reach review without a model call; optional assistant assistance remains available. Analysis is a separate run using frozen quote/rule/duplicate/FX revisions, so changing an exchange rate does not rescan or reinterpret original documents.

Keep a coverage map for every page and text chunk: extracted, selected for vision, omitted with reason or failed. OCR must cover all eligible pages within the declared document limit. Chunk boundaries retain source offsets and overlap mapping. Large text is split into bounded chunks and results merged with conflict detection. Never silently truncate input or treat a budget-limited vision pass as complete coverage.

## Receive and filesystem consistency

Stream an upload to a private temporary path while enforcing byte limits and calculating its hash. Validate the extension, detected media type and allowed signature where applicable. Plain text must decode with the selected supported encoding and contain no forbidden binary payload. Rename the completed file atomically to its immutable server-generated path and synchronize it before the database transaction creates source metadata, the queued job and its audit record. Return 202 only after commit.

Filesystem and database changes are not one atomic transaction. A crash before commit can leave an unreferenced file; a reconciliation command removes old unreferenced temporary/orphan files after a conservative grace period. A committed source whose file is missing is blocked with `ARTIFACT_MISSING`; it is never marked successfully parsed. Backup/restore handles both database and artifact volumes.

File hashes may reuse verified artifacts but cannot automatically merge commercial quotations. Store original filenames only as escaped metadata, never filesystem paths. Reject symlinks and paths outside managed roots. A page preview is a verified, bounded derivative served with a fixed image media type; original HTML/SVG/PDF content is not embedded in the browser.

## Queue, leases and checkpoints

The worker claims one eligible row using a short transaction, row locking and a fresh lease generation. PostgreSQL documents `SKIP LOCKED` as useful for queue-like consumers; the design uses it only for claim selection, not as a general consistency mechanism. [PostgreSQL SELECT reference](https://www.postgresql.org/docs/current/sql-select.html)

Default concurrency is one, lease duration 90 seconds, heartbeat interval 15 seconds and worker poll interval two seconds. Network and parser calls occur outside the claim transaction. Heartbeats and completions update only rows matching the current lease owner and generation. A worker that loses the lease discards its result; it cannot finalize an outdated run.

Commit each successful stage output, checkpoint and event together after verifying the artifact's existence and hash. Append events under a run-row lock, incrementing its sequence in the same transaction. The browser reads `after_sequence`; sequence allocation cannot expose a later event while an earlier event remains uncommitted.

On restart, reclaim expired leases, verify checkpoints and resume from the first missing or incompatible stage. Completed confirmed data is never recreated as a retry side effect. Unique constraints bind a confirmation to its proposal revision and an analysis to its idempotent request. Leases do not make provider calls exactly once.

## Offline parser protocol

The worker publishes exactly one active job at a time into a dedicated input spool: the approved file, a fixed JSON manifest and an atomically published ready marker. Pending jobs and original documents remain in worker-private storage. Mount the active input spool read-only in the parser and a separate bounded output spool read-write; the parser never mounts protected artifact storage. Do not place retained inputs or other cases in either shared spool. Allowed manifest fields are job ID, generation, input hash, permitted media type, parser operation and bounded options; no shell command, executable, image name, URL or arbitrary path is accepted.

The parser container has no network or secrets. It handles one job at a time with fixed executable argument arrays, resource limits and a 60-second deadline. It validates page/pixel/decompressed-size bounds before expensive expansion where the format permits and enforces them again during rendering. Defaults are 256 MiB peak decoded image buffers, 128 MiB total per-job spool and 2 MiB UTF-8 extracted text. Each browser-facing raster preview is at most 2 MiB; a separate OCR raster may use a higher resolution within the same pixel/spool bounds. Exceeding any limit fails with a named limit rather than silently dropping pages or text. Output is published through atomic files with a result manifest listing hashes, lengths, page count and coverage.

The worker treats every parser output as untrusted. Resolve permitted output names relative to a trusted directory descriptor, reject symlinks in every path component, and open only regular files with no-follow semantics. Enforce byte and file-count limits while copying through that descriptor into a new worker-private temporary file; compute and verify the digest over the copied bytes. Validate type, length, page association and current job generation, then synchronize and atomically publish the private copy before committing its database reference. Never move a parser-owned inode into protected storage: the parser could retain a writable handle after validation.

Partial or late output is ignored. Reuse the active spool slot only after the current job has completed or its execution has been terminated, accepted outputs have been imported and the worker has removed that job's shared input/output files. A timeout must stop the child process group before reuse; an unconfirmed stop keeps the slot unavailable. Restarting the parser may repeat work; deterministic input/output fingerprints and generation checks make repeated results safe to reject or reuse. Implement and test read-only inputs, private pending jobs, symlink/special-file rejection, mutation during import, cleanup and slot reuse; a container label alone is not isolation evidence.

## Errors, retries and cancellations

Use stable codes with safe explanations and suggested next actions. Examples include `FILE_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE`, `SCAN_UNAVAILABLE`, `MALWARE_DETECTED`, `PARSE_LIMIT_EXCEEDED`, `OCR_UNREADABLE`, `AI_NOT_CONFIGURED`, `AI_OUTPUT_INVALID`, `AI_BUDGET_EXCEEDED`, `PROVIDER_OUTCOME_UNKNOWN`, `EVIDENCE_INVALID`, `FX_UNAVAILABLE`, `VERSION_CONFLICT` and `ARTIFACT_MISSING`.

Retry explicit transient failures with exponential backoff and jitter: three total attempts per stage, bounded by the run budget. Do not retry rejected formats, malware, unsupported currencies, invalid owner input or exhausted budgets automatically. Invalid structured model output permits at most one corrective request within that total attempt budget; a repeated failure becomes a reviewable error.

For an uncertain provider timeout, retain a call record and budget reservation. Reconcile a provider request ID if the adapter supports it. Otherwise require an explicit retry that explains a second charge may occur; do not repeatedly bill in the background. The owner can continue with manual review when safe extracted artifacts exist.

Cancellation increments the generation and records an event. Check it before each external call and before committing outputs. In-flight provider calls may finish or be billed, but their results cannot mutate the cancelled run. Cleanup preserves originals, confirmed facts and the audit trail.

## Required failure demonstrations

Verify restart after scan and after OCR, provider timeout with uncertain outcome, stale worker completion, concurrent confirmation, corrupted checkpoint, scanner outage, parser timeout, invalid evidence, budget exhaustion, changed FX with parsing reuse, cancelled vision work and loss/recovery of browser connectivity. These are application tests to implement; package validation is not their execution.
