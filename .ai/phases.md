# Development phases

The phases define delivery order, not dates or promised durations. The task graph in [plan.json](plan.json) is authoritative; ready independent tasks may progress while an external prerequisite is unavailable. See the [current state](state/project-state.json) for verification status.

## P01 — Foundation and login

A locally running skeleton with a migrated database and a protected owner session.

| Task | Deliverable | Depends on |
|---|---|---|
| T01 | Create the minimal project and local infrastructure | None |
| T02 | Implement the singleton owner and secure login | T01 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P02 — Cases and durable work

Configurable cases and manual capture backed by durable jobs and audit events.

| Task | Deliverable | Depends on |
|---|---|---|
| T03 | Implement generic cases and versioned requirements | T02 |
| T04 | Implement durable jobs, events and audit | T03 |
| T05 | Capture structured forms and pasted text | T03, T04 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P03 — Safe documents and OCR

Bounded uploaded files reach reviewable text through antivirus and an offline parser.

| Task | Deliverable | Depends on |
|---|---|---|
| T06 | Build upload quarantine and antivirus | T02, T03, T04 |
| T07 | Implement offline parsing and OCR | T06 |
| T08 | Expose processing events and manual document review | T05, T07 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P04 — AI and review

Real provider integration, vision and an assistant produce evidence-backed proposals.

| Task | Deliverable | Depends on |
|---|---|---|
| T09 | Implement the real structured AI transport | T05 |
| T10 | Integrate extraction, OCR reconciliation and vision | T07, T09 |
| T11 | Implement the assistant and owner confirmation | T03, T09 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P05 — Evaluation and reports

Confirmed quotations, duplicate decisions and selected FX produce reproducible reports.

| Task | Deliverable | Depends on |
|---|---|---|
| T12 | Implement document and quotation duplicate review | T10, T11 |
| T13 | Implement exchange-rate selection and snapshots | T03 |
| T14 | Build deterministic comparison and findings | T03, T11, T12, T13 |
| T15 | Create final reports and supplier question drafts | T14, T09 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P06 — Integrated experience

The user can complete the full flow, see progress and recover from failures.

| Task | Deliverable | Depends on |
|---|---|---|
| T16 | Complete the integrated single-user interface | T08, T11, T15 |
| T17 | Verify resumable behavior and operational diagnosis | T04, T10, T16 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## P07 — Verification and delivery

The local application is verified, recoverable and documented for optional hosting.

| Task | Deliverable | Depends on |
|---|---|---|
| T18 | Complete security and deterministic acceptance checks | T16, T17 |
| T19 | Demonstrate genuine text and vision functionality | T10, T11, T15 |
| T20 | Package the working local MVP and deployment guide | T18 |

The phase is complete only when these tasks meet their acceptance criteria and link actual evidence. Keep local, mocked, live-provider and hosted verification distinct.

## Stop scope growth

Do not begin [future roadmap phases](../docs/human/roadmap.md) automatically. First complete the one-owner document-to-report workflow. Live provider credentials and optional hosting access must be reported honestly; they are not replaced by fabricated screenshots or fixture results.
