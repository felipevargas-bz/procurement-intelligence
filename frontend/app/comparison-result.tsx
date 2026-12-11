"use client";

import { businessValue } from "./business-value";
import { useLocale } from "./i18n";
import { priorityLabel } from "./priorities";
import type { Locale } from "./messages";
import { quotationLabel } from "./quotation-label";
import type { IngestionIssue } from "./ingestion-notice";

export interface ResultRow {
  quote_revision_id: string;
  label: string;
  label_style?: string;
  compliance: string;
  canonical_quote_revision_id?: string;
  commercially_comparable?: boolean;
  normalized_price: { amount: string; currency: string } | null;
  facts?: { field: string; status: string; value: unknown; missing_kind?: string }[];
  findings?: { code: string; field?: string; detail: string }[];
}

export interface ComparisonResult {
  comparison_currency?: string;
  preliminary_candidate: string | null;
  ranking: string[];
  unique_quote_count: number;
  quotation_count?: number;
  duplicate_count?: number;
  compliant_quote_count?: number;
  ingestion_issues?: IngestionIssue[];
  recommendation?: RecommendationDecision;
  commercial_differences: { quote_revision_id: string; deltas_from_candidate: Record<string, string> }[];
  rows: ResultRow[];
}

export interface RecommendationDecision {
  code: string;
  message: string;
  policy?: "price_then_delivery" | null;
  criteria: { label: string; direction: "MINIMIZE" | "MAXIMIZE"; display_label?: string }[];
  blocked?: { priority: number; field: string; quotation_revision_ids: string[]; reason: "DATA" | "RATE" };
  basis?: { alternative_revision_id: string; price_delta?: string | null; delivery_days_delta?: string | null } | null;
}

export interface DeclaredDuplicate {
  label: string;
  target: string;
  source_id: string;
  source_revision: number;
  canonical_quote_revision_id: string;
  evidence: { id: string; start: number; end: number; excerpt: string };
}

export interface RateBasis {
  id?: string;
  base_currency: string;
  quote_currency: string;
  rate: string;
  effective_date: string | null;
  mode?: "PROVIDED" | "MANUAL" | "EXTERNAL";
  source_note?: string;
}

export type CrossRate = Pick<RateBasis, "base_currency" | "quote_currency" | "rate">;

export const resultStatus: Record<string, string> = {
  COMPLIANT: "Meets requirements",
  NONCOMPLIANT: "Does not meet a mandatory requirement",
  CLARIFICATION_REQUIRED: "Needs clarification",
  NO_MANDATORY_REQUIREMENTS: "No mandatory requirements",
  DUPLICATE: "Confirmed duplicate · excluded",
};

export function orderedRows<T extends ResultRow>(result: { rows: T[]; ranking: string[] }): T[] {
  const rank = new Map(result.ranking.map((id, index) => [id, index]));
  const position = (row: T) => rank.get(row.quote_revision_id) ??
    (row.compliance === "DUPLICATE" ? Number.POSITIVE_INFINITY : result.ranking.length);
  return [...result.rows].sort((left, right) => {
    const a = position(left), b = position(right);
    return a === b ? 0 : a - b;
  });
}

export function resultName(locale: Locale, row: ResultRow) {
  return quotationLabel(locale, row.label, row.label_style);
}

export function rateText(rate: CrossRate, locale: Locale) {
  return `1 ${rate.base_currency} = ${locale === "es" ? rate.rate.replace(".", ",") : rate.rate} ${rate.quote_currency}`;
}

export function rateSource(rate: RateBasis) {
  if (rate.mode === "EXTERNAL") return rate.base_currency === "USD" && rate.quote_currency === "COP"
    ? "Official Colombian TRM" : "ECB reference rate";
  if (rate.mode === "MANUAL") return "Manual rate";
  return /\bfictici[oa]\b|\bfictional\b|\billustrative\b/i.test(rate.source_note ?? "")
    ? "Fictional supplied rate" : "Provided rate";
}

export function Recommendation({ result, decision = result.recommendation, title, inReport = false }: {
  result: ComparisonResult; decision?: RecommendationDecision; title: string; inReport?: boolean;
}) {
  const { t, locale } = useLocale();
  const candidate = result.rows.find((row) => row.quote_revision_id === result.preliminary_candidate);
  const alternative = result.rows.find((row) => row.quote_revision_id === decision?.basis?.alternative_revision_id);
  const price = decision?.basis?.price_delta;
  const days = decision?.basis?.delivery_days_delta;
  const amount = price && Number(price) !== 0 && result.comparison_currency
    ? businessValue({ amount: price.replace(/^-/, "").replace(/\.00$/, ""), currency: result.comparison_currency }, undefined, locale) : null;
  const names = (rows: ResultRow[]) => new Intl.ListFormat(locale).format(rows.map((row) => resultName(locale, row)));
  const pending = result.rows.filter((row) => row.compliance === "CLARIFICATION_REQUIRED");
  const blocked = decision?.blocked;
  const Heading = inReport ? "h4" : "h2";
  return <>
    <Heading id={title} tabIndex={-1}>{candidate
      ? t("Preliminary recommendation: {quotation}", { quotation: resultName(locale, candidate) })
      : t("No preliminary recommendation")}</Heading>
    {decision && <p>{t(decision.message)}</p>}
    {candidate && pending.length > 0 && <p>{t("Awaiting technical clarification: {quotations}.", { quotations: names(pending) })}</p>}
    {blocked && <p>{t(blocked.reason === "RATE" ? "Priority {number} ({criterion}): a conversion rate is missing for {quotations}."
      : "Priority {number} ({criterion}): missing information for {quotations}.", {
      number: blocked.priority, criterion: t(blocked.field),
      quotations: names(result.rows.filter((row) => blocked.quotation_revision_ids.includes(row.quote_revision_id))),
    })}</p>}
    {Boolean(decision?.criteria.length) && <div className="recommendation-criteria">
      <p>{t("Priorities")}</p>
      <ol>{decision?.criteria.map((criterion, index) => <li key={index}>
        {priorityLabel(locale, criterion.label, criterion.direction, criterion.display_label)}
      </li>)}</ol>
    </div>}
    {alternative && <p>
      {amount && t(Number(price) > 0 ? "Costs {amount} less than {quotation}." : "Costs {amount} more than {quotation}.",
        { quotation: resultName(locale, alternative), amount })}
      {amount && days && Number(days) !== 0 && " "}
      {days && Number(days) !== 0 && t(Number(days) > 0 ? "Arrives {days} days earlier than {quotation}." : "Arrives {days} days later than {quotation}.",
        { quotation: resultName(locale, alternative), days: days.replace(/^-/, "") })}
    </p>}
  </>;
}

export function DuplicateLabel({ row, rows }: { row: ResultRow; rows: ResultRow[] }) {
  const { t, locale } = useLocale();
  const original = rows.find((item) => item.quote_revision_id === row.canonical_quote_revision_id);
  if (!original) return t("Confirmed duplicate · excluded");
  const name = resultName(locale, original);
  const prefix = locale === "es" ? /^Cotización / : /^Quotation /;
  return t(row.facts ? "Duplicate of {quotation}" : "Duplicate of quotation {quotation}",
    { quotation: name.replace(prefix, "") });
}
