"use client";

import { LoadingStatus } from "./loading-status";
import { useState } from "react";
import { useLocale } from "./i18n";
import { businessValue } from "./business-value";
import type { SourceField } from "./field-values";

export interface TextEvidence {
  id: string;
  excerpt: string;
  start: number;
  end: number;
}
export interface Offer {
  id: string;
  label: string | null;
  label_style?: string | null;
  confirmed: boolean;
  manual?: boolean;
  rejected_at: string | null;
}
interface RateCandidate {
  id: string;
  base_currency: string;
  quote_currency: string;
  rate: string;
  fictional: boolean;
  snapshot_id: string;
  evidence: TextEvidence;
}
interface DuplicateReference {
  label: string;
  target: string;
  resolved: boolean;
  target_proposal_id?: string;
  proposal_id?: string;
  evidence: TextEvidence;
}
export interface Extraction {
  extraction_status: string | null;
  error_code: string | null;
  method?: string;
  provider_error_code?: string | null;
  additional_detail_status?: "COMPLETE" | "PARTIAL" | "UNAVAILABLE" | null;
  rates?: RateCandidate[];
  duplicate_references?: DuplicateReference[];
  unresolved_count?: number;
  unresolved_fragments?: { label: string | null; evidence: TextEvidence }[];
  reconciliation?: {
    proposal_id: string; label: string; fields: { field: string; value: unknown; evidence_refs: string[] }[];
    evidence: TextEvidence[];
  }[];
}
const active = new Set(["QUEUED", "RUNNING", "WAITING_RETRY"]);
const reasons: Record<string, string> = {
  AI_NOT_CONFIGURED: "Automatic extraction is unavailable.",
  AI_OUTPUT_INVALID: "The provider returned details we could not verify.",
  AI_NO_PROPOSAL: "We could not identify a quotation with verifiable details.",
  AI_BUDGET_EXCEEDED: "Automatic extraction reached its processing limit.",
  NO_FIELD_SCHEMA: "Publish requirements before entering quotation details.",
  PROVIDER_OUTCOME_UNKNOWN: "The provider did not confirm the outcome.",
  PROVIDER_TEMPORARILY_UNAVAILABLE: "The AI provider is temporarily unavailable. Try again later.",
  PROVIDER_UNAVAILABLE: "The application could not connect to the AI provider.",
  PROVIDER_RATE_LIMITED: "Wait for the provider quota to recover before submitting again.",
};

export function PastedResult({
  state, result, offers, fields, busy, archived, canWrite, reviewOffer, viewEvidence, action,
  currency, selectedRate, compact,
}: {
  state?: string; result?: Extraction | null; offers: Offer[]; fields: SourceField[];
  busy: boolean; archived: boolean; canWrite: boolean; compact?: boolean;
  currency: string; selectedRate?: string;
  reviewOffer: (id: string) => void; viewEvidence: (evidence: TextEvidence) => void;
  action: (mode: "retry" | "manual" | "rate", rateId?: string) => void;
}) {
  const { t, locale } = useLocale();
  const [confirmRetry, setConfirmRetry] = useState(false);
  const working = active.has(state ?? "");
  const failed = !working && (state === "FAILED" || ["FAILED", "UNAVAILABLE"].includes(result?.extraction_status ?? ""));
  const code = result?.error_code ?? result?.provider_error_code;
  const uncertain = ["PROVIDER_OUTCOME_UNKNOWN", "PROVIDER_TEMPORARILY_UNAVAILABLE"].includes(code ?? "");
  const cancelled = state === "CANCELLED";
  const partial = !working && result?.extraction_status === "PARTIAL";
  const status = working ? "Text saved. Extracting quotations…"
    : failed ? "Text saved. We could not extract the quotations automatically."
    : cancelled ? "Text saved. Extraction was cancelled."
    : partial ? "Some quotations are ready to review. Other details need attention."
    : compact && offers.some((offer) => !offer.rejected_at) ? "Quotations ready for review." : "Original text saved.";
  return <div className="pasted-result">
    {working ? <LoadingStatus label={t(status)} /> : <p role={failed ? "alert" : "status"}>{t(status)}</p>}
    {failed && code && reasons[code] && <p>{t(reasons[code])}</p>}
    {!working && !failed && result?.additional_detail_status === "PARTIAL" &&
      <p>{t("Some additional details could not be checked. You can still review the extracted facts.")}</p>}
    {result?.method === "source_text_fallback" && <p>{t("These details were identified directly in the original text. Review the passages before confirming.")}</p>}
    {result?.unresolved_count ? <p>{t("Parts of the text still need review.")}</p> : null}
    {!compact && result?.duplicate_references?.filter((copy) => !copy.proposal_id).map((duplicate) => <div className="pasted-context" key={duplicate.evidence.id}>
      <strong>{t("Source-declared duplicate")}</strong>
      <p>{t(duplicate.resolved ? "{label} is identified in the source as a copy of {target}."
        : "{label} refers to {target}. The matching offer still needs clarification.",
      { label: duplicate.label, target: duplicate.target })}</p>
      <button type="button" className="quiet-button" onClick={() => viewEvidence(duplicate.evidence)}>{t("View duplicate declaration")}</button>
    </div>)}
    {result?.rates?.map((rate) => <div className="pasted-context" key={rate.id}>
      <strong>{t("Provided rate")}</strong>
      <p>1 {rate.base_currency} = {locale === "es" ? rate.rate.replace(".", ",") : rate.rate} {rate.quote_currency}</p>
      <p>{t(rate.fictional ? "Fictional rate supplied in the original text." : "Rate supplied in the original text.")} {t("Reference date not supplied")}</p>
      {currency !== rate.base_currency && currency !== rate.quote_currency &&
        <p>{t("This rate does not cover the comparison currency ({currency}).", { currency })}</p>}
      <div className="source-actions">
        <button type="button" className="quiet-button" onClick={() => viewEvidence(rate.evidence)}>{t("View rate evidence")}</button>
        {selectedRate === rate.snapshot_id ? <span>{t("Selected for comparison")}</span>
        : !archived && canWrite && <button type="button" disabled={busy || working} onClick={() => action("rate", rate.id)}>
          {t(selectedRate ? "Replace selected rate with this one" : "Use this provided rate")}
        </button>}
      </div>
    </div>)}
    {result?.unresolved_fragments?.length ? <details>
      <summary>{t("Unresolved passages")}</summary>
      <ul>{result.unresolved_fragments.map((fragment) => <li key={fragment.evidence.id}>
        <button type="button" className="quiet-button" onClick={() => viewEvidence(fragment.evidence)}>
          {t("Review unresolved passage")}{fragment.label ? ` · ${fragment.label}` : ""}
        </button>
      </li>)}</ul>
    </details> : null}
    {result?.reconciliation?.length ? <details>
      <summary>{t("New readings for review")}</summary>
      <p>{t("Reprocessing found differences. Saved values and your corrections are unchanged.")}</p>
      {result.reconciliation.map((reading) => <div key={reading.proposal_id}>
        <ul>{reading.fields.map((fact) => {
          const field = fields.find((item) => item.key === fact.field);
          const excerpts = reading.evidence.filter((evidence) => fact.evidence_refs.includes(evidence.id));
          return <li key={fact.field}>{t(field?.label ?? "Additional detail")} · {businessValue(fact.value, field, locale)}
            {excerpts.map((evidence) => <p key={evidence.id}><q>{evidence.excerpt}</q></p>)}</li>;
        })}</ul>
        <button type="button" onClick={() => reviewOffer(reading.proposal_id)}>{t("Review saved quotation")}</button>
      </div>)}
    </details> : null}
    {confirmRetry && uncertain && <p>{t("Retrying may incur another charge.")}</p>}
    <div className="source-actions">
      {!archived && canWrite && !working && <>
        {failed || partial || cancelled ? <button type="button" disabled={busy} onClick={() => {
          if (uncertain && !confirmRetry) setConfirmRetry(true);
          else { setConfirmRetry(false); action("retry"); }
        }}>{t(confirmRetry && uncertain ? "Retry with the provider" : "Retry extraction")}</button>
          : <details><summary>{t("Extraction options")}</summary>
            <button type="button" disabled={busy} onClick={() => action("retry")}>{t("Retry extraction")}</button>
          </details>}
        {failed && fields.length > 0 && <button type="button" className="quiet-button" disabled={busy}
          onClick={() => action("manual")}>{t("Enter details manually")}</button>}
      </>}
    </div>
  </div>;
}
