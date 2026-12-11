# Product overview

## What the MVP does

Procurement Intelligence helps one person turn quotations, documents and manually supplied information into a clear comparison. It preserves where each value came from, identifies missing information and evaluates the offers against requirements chosen for that case.

This package specifies the application and its development steps. It does not contain a completed or deployed application. The executable acceptance checks described here remain pending until implementation provides evidence.

The owner signs in with one configured username and password. There is no registration, team management or separate approver. The same person reviews extracted information and confirms the report. A report records that person's confirmation; it does not imply an independent review or a purchase order.

## The complete journey

1. **Create a case.** Give it a title, comparison currency, fields and requirements. A requirement may check a number, an allowed value, a missing field or a capacity with a specific unit and operating rating. Preferences such as lowest price remain separate from mandatory conditions.
2. **Add information.** Complete a form, paste text from an email, or upload a PDF, TXT, PNG or JPEG. Pasted email is manual input; the application does not connect to an inbox. Each original input remains available as evidence.
3. **Let the application prepare a proposal.** Safe document processing obtains text, OCR reads scanned pages and vision helps with selected difficult pages. The AI assistant proposes structured fields and can revise that proposal in response to the owner's instructions.
4. **Review and correct.** View a proposed value beside its source. Missing information remains unknown. Conflicting readings appear for review. Corrections create a new revision without rewriting the original document.
5. **Resolve duplicates and choose a rate.** Confirm whether apparent duplicates are the same quotation. Select the supplied rate, enter a manual rate, or request the supported live reference rate. The application records the choice and effective date.
6. **Compare and report.** Deterministic rules produce pass, fail or unknown outcomes. The report includes comparable amounts, findings, evidence references, assumptions and draft questions for suppliers. Download JSON and Markdown. Supplier messages remain drafts.

The processing timeline shows what has actually happened. A retry continues from valid saved checkpoints. Closing the browser does not erase an accepted source or stop a durable background job.

## What each part is responsible for

| Part | Responsibility |
|---|---|
| Owner | Set requirements, inspect evidence, correct proposals, confirm duplicates and finalize a report |
| AI assistant | Suggest structured information, explain supplied evidence and draft clarification questions |
| Rule engine | Apply the confirmed requirements and calculate reproducible results |
| Document pipeline | Preserve inputs, inspect files, extract content and save progress |
| Database | Retain cases, versions, processing state, rate snapshots, audit records and reports |

AI output cannot confirm a quotation, change published requirements, finalize a report or send a message. An extracted statement means the source contains that statement; it is not independent verification of the supplier's claim.

## Reference case

The only mandatory requirement in the reference example is **at least 1,200 kW COP**. There is no stated budget cap, delivery deadline or minimum warranty.

| Offer | Declared capacity | Amount | Delivery | Warranty | Capacity result |
|---|---|---|---|---|---|
| A | 1,200 kW COP | USD 185,000 | 21 days | 12 months | Pass |
| B | 1,500 kVA PRP | USD 160,000 | 14 days | Unknown | Unknown |
| C | 1,250 kW COP | EUR 170,000 | 35 days | Unknown | Pass |
| A2 | Same quotation as A | Same as A | Same as A | Same as A | Confirmed duplicate of A |

At the supplied **1 EUR = 1.10 USD**, C becomes **USD 187,000**. A is USD 2,000 cheaper and 14 days earlier than C. It is a preliminary candidate among those comparable offers; B still needs clarification. The system must not invent a conversion from kVA PRP into kW COP. Missing warranties produce findings unless a warranty rule has explicitly been added.

## Practical boundaries

The backend, database and document services run locally in Docker. A small web application can run locally or on Vercel. The local machine must remain online for remote access. AI model credentials are required for real model calls; a clearly labeled fixture mode supports development but does not satisfy live AI acceptance.

Uploads are bounded to 3 MiB per file, one file per request, with document page and image pixel limits. Oversized files receive an actionable rejection before expensive processing. Antivirus failure blocks binary document processing; the application must not quietly skip that protection.

The MVP includes simple operational status, audit history and recovery. Team permissions, enterprise identity, large document storage and specialized monitoring consoles are later options in the [roadmap](roadmap.md).

Read [the interface design](ux.md) to understand the screens, [the document and AI design](documents-and-ai.md) for extraction behavior, [the evaluation design](evaluation.md) for decision rules, and [the architecture](architecture.md) for implementation boundaries.
