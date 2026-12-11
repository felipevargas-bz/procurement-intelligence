# Active scope and decisions

The owner's accepted simplification is authoritative: **one account, one small usable interface, backend, database and the complete document/AI evaluation flow**. This document prevents an implementation agent from reintroducing superseded complexity.

| Decision | Reason | Revisit only when |
|---|---|---|
| One owner account, password and server-side sessions | Small understandable login; revocation stays under application control | Additional people or stronger phishing resistance become an explicit requirement |
| Same-origin frontend server proxy | Avoids third-party cookie dependencies between the hosted UI and a local API tunnel | A different tested deployment topology is required |
| FastAPI modular backend and PostgreSQL | Familiar typed API and a single durable source of truth | Demonstrated workload needs a change |
| One database-backed worker, no Redis | Retries/checkpoints without operating a second queue datastore | Measured throughput or isolation requirements justify a broker |
| Quarantine, antivirus and offline parser | Uploaded bytes are untrusted, even in a single-owner app | Never remove without a replacement control |
| OCR plus selected vision pages | Reliable text recovery with bounded provider use | Measured extraction errors justify another method |
| AI proposals plus owner confirmation | Keeps extraction assistance reviewable and prevents silent fact invention | A separately evaluated automation policy is authorized |
| Typed configurable rules, no executable expressions | Reuse across cases without arbitrary code execution | A constrained expression language is explicitly designed and reviewed |
| Provided/manual/live supported FX snapshot | Reproducible calculations and visible source choice | New currencies or a separate official TRM adapter are needed |
| JSON and Markdown reports | Portable exports with little implementation overhead | Styled PDF/office export becomes a priority |
| Database events and structured logs | Enough diagnosis and traceability for one local installation | Operational volume justifies dedicated tooling |

The single owner reviews and finalizes their own report. A second approver is not required. Existing live credentials may be configured without changing the feature scope; public deployment still needs actual infrastructure access and verification.

No assumption creates a business requirement. In the reference case only the 1,200 kW COP minimum is mandatory; the missing warranty is a finding. B cannot be safely compared for capacity until clarified. A is a preliminary candidate among comparable A/C, not an automatically awarded contract.

Proprietary project ownership, all-English code/docs and no Git initialization remain active. The full specification is a build plan, not a claim that an expanded production platform was completed in an assessment timebox.
