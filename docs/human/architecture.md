# Architecture

## A small application with clear responsibilities

This MVP serves one owner. It has a web interface, one backend, a PostgreSQL database and a background worker. File scanning and document parsing run in separate containers because uploaded files are untrusted. These are implementation requirements; this documentation package does not contain a running application.

The backend is a modular FastAPI application. Keep authentication, cases, documents, extraction, evaluation and reporting as modules in the same codebase. SQLAlchemy handles persistence and Alembic handles schema migrations. Use the same application image for the API and worker, with different entry points. A minimal Next.js/TypeScript frontend supports local use and deployment to Vercel.

```mermaid
flowchart TD
    Browser["Owner's browser"] --> Web["Web interface and same-origin proxy"]
    Web --> API["FastAPI backend"]
    API --> DB[("PostgreSQL")]
    API --> Files["Private file storage"]
    Worker["One background worker"] --> DB
    Worker --> Files
    Worker --> Scanner["Private antivirus"]
    Worker --> Spool["Bounded parser spool"]
    Parser["Offline document parser"] --> Spool
    Worker --> Providers["Configured AI and exchange-rate services"]
```

## Why the browser uses one origin

The browser calls `/api/*` on the same host that serves the interface. A small server route forwards supported operations to the configured backend `/v1/*`. Locally, that target is the private or loopback API. On Vercel, it is a stable HTTPS tunnel to the owner's machine.

This arrangement keeps login cookies on the frontend host and avoids depending on third-party cookies between a hosting domain and an unrelated tunnel domain. It also keeps the backend address and proxy credential out of browser bundles. Next.js route handlers provide the server-side request/response boundary; implementation must follow the current [route handler documentation](https://nextjs.org/docs/app/api-reference/file-conventions/route).

The proxy is deliberately narrow: fixed upstream, explicit path/method allowlist, bounded request/response sizes, no redirects and no arbitrary URL parameter. It does not evaluate procurement rules or store documents. Long work runs after the backend accepts a durable job; the proxy never waits for OCR or a model response.

## Runtime components

| Component | Responsibility | Exposure |
|---|---|---|
| Web | Screens, same-origin API proxy, secure cookies | Local loopback or public HTTPS |
| API | Validate requests, authorize session, save inputs, create jobs, read results | Private locally; protected tunnel remotely |
| Worker | Execute bounded jobs, call providers, record checkpoints | No published port |
| PostgreSQL | Business records, sessions, jobs, events, audit history | Private network; no public port |
| ClamAV | Inspect uploaded bytes before parsing | Private scanner connection only |
| Offline parser | Extract text, render controlled pages, run OCR | No network, credentials or database connection |

There is no separate identity server, Redis, distributed queue, vector database or monitoring platform in the MVP. PostgreSQL is the durable job source. One worker and one parser are sufficient for the initial owner workflow.

## Data and ownership

Use relational tables for record identity, relationships, lifecycle and version pointers. Structured extracted fields and rule configuration may use validated JSONB. Do not store an unvalidated model response as an accepted quotation.

| Record group | What remains available after a restart |
|---|---|
| Owner and sessions | One account, password hash, expiring/revocable sessions |
| Cases and requirements | Case details and published field/rule revisions |
| Sources and artifacts | Original bytes or manual text, hashes, extraction/OCR outputs |
| Proposals and quotations | Suggested fields, evidence references, human corrections and confirmed revisions |
| Analysis and reports | Exact input revisions, selected rate, rule results and finalized report |
| Jobs, checkpoints and events | Current stage, attempts, resumable artifacts and ordered timeline |
| Audit events | Who performed a meaningful action, when, what revision changed and its reason |

All business records belong to the single owner implicitly. Still validate that a source, proposal, quotation or report belongs to the case named in a request. A guessed identifier must not bypass relationship checks. Preserve human edits as new revisions; never overwrite the evidence used by a finalized report.

Files live outside the database in private Docker volumes. A database row records each file's generated storage key, digest, size and security state. Storage paths are never supplied by the browser or model. The original quarantine volume is not mounted inside the parser. The worker exposes only the active job through read-only parser input, keeps pending jobs private, and imports bounded output into new worker-private files before attaching verified artifacts to a source.

## Request and background work boundaries

A request validates, persists and returns. A job performs scanning, parsing, OCR, extraction or report generation. The interface polls persisted run events every two seconds while work is active. Refreshing the browser does not interrupt a job, and restarting the worker does not discard committed checkpoints.

Database transactions remain short. A worker claims work, commits its lease, performs an external operation, then conditionally commits the result against the same lease generation. Never hold a database lock while waiting on antivirus, a parser or an AI service. See [the pipeline contract](../../specs/pipeline.md) for states, retries and fencing.

## Local and hosted operation

Local operation must work without Vercel or DNS credentials. The hosted interface is an additional deployment profile of the same application. It depends on the owner's machine, tunnel and network remaining available. A disconnected machine produces an explicit service-unavailable state, not a successful empty result.

The initial upload cap is **3 MiB per file and 4 MiB per request**, with one file per request. Keep the same cap in local and hosted profiles so behavior stays predictable. [Vercel documents platform body limits](https://vercel.com/docs/functions/limitations); verify the actual deployment path before release and do not rely on an optional large-request feature. Large-file direct uploads belong to a later phase.
