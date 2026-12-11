# Interface and interaction design

## Design goal

The owner should always be able to answer: What information is present? Where did it come from? What needs my attention? What can I do next? Keep the main task visible and place technical details in an expandable status panel.

Use English throughout the application. Prefer familiar actions: **Add information**, **Review**, **Save draft**, **Confirm quotation**, **Compare**, **Finalize report** and **Download**. A model response is a **proposal** until the owner confirms it.

## Six views

| View | Main content and primary action | Required states |
|---|---|---|
| Sign in | Username, password, show-password control, Sign in | Invalid credentials, rate limit, unavailable backend; no account creation |
| Cases | Searchable case list, last activity, unresolved items, Create case | Empty list, loading, failed load, populated list |
| Case workspace | Title, typed fields, mandatory rules, preferences, source list, Add information | Unsaved edits, saved draft, published rule version, upload rejection |
| Source review | Saved timeline, source excerpt or safe page preview, proposed fields, assistant panel, Confirm quotation | Processing, waiting for review, conflict, failed step, quarantine, corrected revision |
| Comparison and report | Rule outcomes, normalized amounts, duplicate groups, findings, evidence, report revision | Analysis pending, clarification required, failed analysis, draft report, finalized snapshot |
| Settings and status | Account/session status, selected provider capability, rate options, scanner/worker status, recent failures | Ready, provider not configured, scanner unavailable, service degraded |

Settings shows whether a credential is configured, never its secret value. Password creation and recovery use a trusted local command rather than a public reset page. A failed optional live rate service does not prevent the owner from explicitly choosing a manual rate.

The assistant panel identifies the configured processing provider and explains that selected text or page images are sent to it. Keep this notice visible where assistance is requested; do not imply that all processing remains on the local machine. Operator configuration must record the provider's applicable data-retention settings without promising controls the provider does not offer.

## Information entry and source review

The Add information panel has **Form**, **Paste text** and **Upload file** tabs. Show file types and limits before selection. Accept one file per request; a multi-file selection can become a sequential list of independent uploads with their own status and retry controls. Drag and drop must have an equivalent file-picker button.

Save the original text separately from the assistant's formatted proposal. Ask the assistant to organize or clarify information without silently replacing the source. Changes such as “delivery is 18 days” become attributable owner corrections, not invented supplier evidence. The proposal displays changed values and unresolved fields before confirmation.

On a wide screen, place the source and proposed fields side by side. On a narrow screen, use Source and Fields tabs and preserve the selected field. Each field can reveal its page, excerpt or manual-entry provenance. An unknown value uses **Not provided**; a conflicting value uses **Conflicting sources** with the competing evidence. Do not present invented confidence percentages.

Before confirmation, display errors next to their fields and an error summary linked to those fields. Keep valid input intact. Saving a draft does not make it eligible as confirmed quotation data. If a stale revision conflicts with a newer saved version, show the changes and require a deliberate reload or merge; never silently overwrite.

## Honest progress and recovery

Render the timeline from persisted backend events, not frontend timers. Display the current stage, completed stages, timestamps, attempts and the next action. A stage with an unknown duration uses an indeterminate activity indicator. Never synthesize “90% complete.” OCR and vision may be **Not needed**, rather than failed or falsely completed.

During normal processing poll periodically; pause unnecessary background polling and refresh on return. A lost connection changes the connection indicator, not the saved job state. Retry acts on the saved failed run and shows what will be reused. Cancellation is acknowledged only when the backend records it; a provider call already in flight may finish and incur cost.

An error tells the owner what happened, whether the original input is safe, what action is available and a support reference. Keep stack traces, internal paths and credentials out of the interface. A scanner failure offers retry after service recovery; it never offers bypass. A model failure can offer manual completion of fields while keeping the missing AI verification visible.

Warn before the idle session expires and let an authenticated, active owner extend it through explicit interaction. Background polling must not keep the session alive indefinitely. Save editable drafts to the backend during active work; do not persist commercial source text in browser storage. After a fresh sign-in, reopen the last saved draft. Indicate clearly when a last unsaved edit could not be saved.

## Comparison and decision language

Keep **requirement outcome**, **missing information** and **commercial preference** in separate columns. Use text labels with icons in addition to colors. An offer that fails a mandatory rule remains distinguishable from one that cannot yet be evaluated.

Show the selected exchange rate with direction, source kind, effective date and analysis snapshot. Changing the rate creates a new analysis; the old report remains unchanged. Duplicate groups show their reason and confirmation status. A duplicate document cannot by itself hide an independent offer that uses the same datasheet.

For the reference case, show A and C as capacity passes, B as requiring capacity clarification, and A2 as the confirmed duplicate of A. Label the recommendation **Preliminary candidate** while material information remains unresolved. The Finalize action records the owner's reviewed snapshot and outstanding qualifications. It must not say “Purchase approved” or imply supplier communication.

## Accessibility target

Target WCAG 2.2 level AA and verify the complete core journey. Provide semantic headings and table headers, explicit labels, visible keyboard focus, logical focus movement, text alternatives, accessible status announcements, sufficient contrast and usable zoom/reflow. Permit password managers and paste. Avoid inaccessible authentication puzzles. Keep actionable controls at least 24 by 24 CSS pixels or satisfy the spacing exception; use larger controls where practical. Normal text needs at least 4.5:1 contrast, and qualifying large text at least 3:1. These are design requirements, not a completed conformance claim. See the [W3C WCAG 2.2 recommendation](https://www.w3.org/TR/WCAG22/).

Automated checks complement manual keyboard, zoom, screen-reader and error-recovery checks. Confirm focus is not hidden by sticky panels. Announce a new processing state without moving focus or repeatedly reading every polling result. Mark decorative icons as decorative and give icon-only buttons accessible names.

## Minimum visual system

Use a light neutral background, dark text and a restrained blue accent. Keep one primary action per panel. Use consistent spacing, border radius and typography tokens. Tables may scroll within a labeled region on narrow screens; the entire page should remain usable. Motion is optional and respects reduced-motion preferences. Do not build a separate design-system product before the six views work.
