"use client";

import { LoadingStatus } from "./loading-status";
import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useState } from "react";
import { api, write } from "./client";
import { DuplicateLabel, Recommendation, orderedRows, rateSource, rateText, resultName, resultStatus, type ComparisonResult, type CrossRate, type DeclaredDuplicate, type RateBasis, type RecommendationDecision } from "./comparison-result";
import { businessValue, findingCopy } from "./business-value";
import type { SourceField } from "./field-values";
import { QuotationDetails, type QuotationDetail } from "./quotation-details";
import { IngestionNotice, type IngestionIssue } from "./ingestion-notice";

type Question = { quote_revision_id: string; index: number; text: string };
interface Report {
  id: string;
  revision: number;
  recommendation?: RecommendationDecision;
  question_translations?: Record<string, Record<number, string>>;
  status: "DRAFT" | "FINALIZED";
  content: {
    case_title: string;
    issues: { id: string; code: string; field?: string; rule_id?: string; detail: string; quote_revision_id?: string; quotation?: string; acknowledge: boolean }[];
    supplier_question_drafts: { quote_revision_id: string; quotation: string; questions: { text: string; issue_ids?: string[]; owner_edited?: boolean }[] }[];
    inputs: {
      case_description?: string;
      requirements: { definition: { fields: SourceField[]; rules: { id: string; label: string; mandatory: boolean; operator?: string; unit?: string; rating?: string }[] } };
      fx_snapshot: RateBasis | null;
      fx_snapshots?: RateBasis[];
      fx_cross_rates?: CrossRate[];
      duplicate_decisions: { quote_revision_id: string; canonical_quote_revision_id: string; decision: string; reason: string }[];
      declared_duplicates?: DeclaredDuplicate[];
      quotes: { revision_id: string; label: string; definition: { quotation_label?: string; label_style?: string;
        evidence?: { id: string; page?: number; excerpt: string }[]; additional_details?: QuotationDetail[] } }[];
    };
    result: ComparisonResult;
  };
}

export function ReportPanel({ analysisId, csrf, archived, open, onBack, declaredDuplicates, onProcessing }: {
  analysisId: string; csrf: string; archived: boolean; open: boolean; onBack: () => void; declaredDuplicates?: DeclaredDuplicate[];
  onProcessing: (issue: IngestionIssue) => void;
}) {
  const { t, locale } = useLocale();
  const base = `/api/analyses/${analysisId}/reports`;
  const [report, setReport] = useState<Report>();
  const [questions, setQuestions] = useState<Question[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState<"report" | "questions">();

  const [loading, setLoading] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!open || report || unavailable) return;
    let active = true;
    setLoading(true);
    setError("");
    void (async () => {
      try {
        const existing = await api<Report | null>(base, undefined, true);
        if (!active) return;
        if (existing) setReport(existing);
        else if (archived) setUnavailable(true);
        else {
          const draft = await api<Report>(base, write(csrf, "POST", {}));
          if (active) setReport(draft);
        }
      } catch (failure) {
        if (active) setError(failure instanceof Error ? failure.message : "The report could not be updated.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => { active = false; };
  }, [base, open, csrf, archived, report, unavailable, retry]);

  async function action(target: "report" | "questions", callback: () => Promise<Report>, message: string) {
    if (saving) return;
    setSaving(target);
    setError("");
    setNotice("");
    try {
      setReport(await callback());
      setQuestions([]);
      setNotice(message);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("The report could not be updated."));
    } finally {
      setSaving(undefined);
    }
  }

  function finalize(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!report) return;
    const form = new FormData(event.currentTarget);
    const ownerNote = String(form.get("note") ?? "").trim();
    void action("report", () => api<Report>(`/api/reports/${report.id}/finalize`, write(csrf, "POST", {
      acknowledged_findings: report.content.issues.filter((issue) => issue.acknowledge).map((issue) => issue.id),
      ...(ownerNote ? { owner_note: ownerNote } : {}),
    }, report.revision)), "Report version saved.");
  }

  const content = report?.content;
  const originalRate = content?.inputs.fx_snapshot;
  const rates = content?.inputs.fx_snapshots ?? (originalRate ? [originalRate] : []);
  const fields = content?.inputs.requirements.definition.fields ?? [];
  const rows = content ? orderedRows(content.result) : [];
  const candidate = content?.result.preliminary_candidate;
  const conversionIssues = new Set(content?.issues.filter((issue) => issue.code === "PRICE_NOT_COMPARABLE").map((issue) => issue.id));
  const issues = (content?.issues ?? []).filter((issue) => !["CONFIRMED_DUPLICATE", "RULE_FAIL", "PRICE_NOT_COMPARABLE"].includes(issue.code));
  const supplierDrafts = (content?.supplier_question_drafts ?? []).map((draft) => ({
    ...draft,
    questions: draft.questions.map((question, index) => ({ question, index })).filter(({ question }) =>
      question.owner_edited || !question.issue_ids?.length || !question.issue_ids.every((id) => conversionIssues.has(id))),
  })).filter((draft) => draft.questions.length);
  const shownFacts = fields.filter((field) => ["price", "delivery_days", "warranty_months"].includes(field.key) ||
    rows.some((row) => row.facts?.some((fact) => fact.field === field.key && fact.status === "KNOWN")));
  const groups = new Map<string, typeof issues>();
  for (const issue of issues) {
    const key = issue.quote_revision_id ?? issue.quotation ?? "";
    const entries = groups.get(key) ?? [];
    entries.push(issue);
    groups.set(key, entries);
  }
  function quoteName(id: string, fallback: string) {
    const row = rows.find((item) => item.quote_revision_id === id);
    return row ? resultName(locale, row) : fallback;
  }
  function issueCopy(issue: NonNullable<Report["content"]>["issues"][number]) {
    const field = fields.find((entry) => entry.key === issue.field);
    if (issue.code === "FIELD_MISSING" && field && /warranty|garant[ií]a/i.test(`${field.key} ${field.label}`)) {
      return t("Warranty not stated");
    }
    if (issue.code === "RULE_UNKNOWN") {
      const rule = content?.inputs.requirements.definition.rules.find((item) => item.id === issue.rule_id);
      if (rule?.operator === "rated_capacity_at_least" && rule.unit && rule.rating) {
        return t("Clarify capacity in {unit} {rating}.", { unit: rule.unit, rating: rule.rating });
      }
    }
    return findingCopy(issue, fields, locale);
  }

  return <section className="report-panel" hidden={!open} aria-labelledby="comparison-report-title">
    <header className="report-toolbar">
      <div><h2 id="comparison-report-title" tabIndex={-1}>{t("Report preview")}</h2>
        {report && <p>{t(report.status === "DRAFT" ? "Draft report" : "Finalized report")} · {t("Revision")} {report.revision}</p>}
      </div>
      <button type="button" className="quiet-button" onClick={onBack}>{t("Back to comparison")}</button>
    </header>
    {error && <p role="alert">{t(error)}</p>}
    {notice && <p role="status">{t(notice)}</p>}
    {loading && !report && <LoadingStatus label={t("Opening report preview…")} />}
    {error && !report && !loading && <button type="button" onClick={() => setRetry((value) => value + 1)}>{t("Try again")}</button>}
    {unavailable && <p>{t("This archived comparison has no saved report.")}</p>}
    {report && content && <>
      <IngestionNotice issues={content.result.ingestion_issues} onOpen={onProcessing} />
      <section className="report-section report-conclusion" aria-labelledby="report-conclusion-title">
        <h3 id="report-conclusion-title">{t("Conclusion")}</h3>
        <Recommendation result={content.result} decision={report.recommendation}
          title="report-recommendation" inReport />
      </section>
      <section className="report-section" aria-labelledby="report-results-title">
        <div className="comparison-section-heading">
          <h3 id="report-results-title">{t("Quotation comparison")}</h3>
          <p>{t("{count} unique quotations.", { count: content.result.unique_quote_count })}</p>
        </div>
        <ul className="report-results">{rows.map((row) => <li key={row.quote_revision_id}>
          <strong>{resultName(locale, row)}</strong>
          <span>{row.compliance === "DUPLICATE" ? <DuplicateLabel row={row} rows={rows} /> : t(resultStatus[row.compliance] ?? row.compliance)}</span>
          {row.normalized_price && <span className="amount">{businessValue(row.normalized_price, undefined, locale)}</span>}
          {row.compliance !== "DUPLICATE" && <dl className="report-row-facts">{shownFacts.map((field) => {
            const fact = row.facts?.find((entry) => entry.field === field.key);
            return <div key={field.key}><dt>{t(field.label)}</dt><dd>{fact?.status === "KNOWN" ? businessValue(fact.value, field, locale)
              : t(fact?.missing_kind === "NOT_PROVIDED" || fact?.missing_kind === "EXPLICIT_UNKNOWN" ? "Not provided" : "Needs review")}</dd></div>;
          })}</dl>}
          {row.compliance !== "DUPLICATE" && <QuotationDetails details={
            content.inputs.quotes.find((quote) => quote.revision_id === row.quote_revision_id)?.definition.additional_details
          } />}
          {row.quote_revision_id === candidate && <small className="recommendation-label">{t("Preliminary recommendation")}</small>}
        </li>)}{(content.inputs.declared_duplicates ?? declaredDuplicates)?.map((copy) => <li key={copy.evidence.id}>
          <strong>{t("Quotation {label}", { label: copy.label })}</strong>
          <span>{t("Duplicate of quotation {quotation}", { quotation: copy.target })}</span>
          <q>{copy.evidence.excerpt}</q>
        </li>)}</ul>
      </section>
      <section className="report-section" aria-labelledby="report-clarifications-title">
        <h3 id="report-clarifications-title">{t("Outstanding clarifications")}</h3>
        {groups.size ? [...groups].map(([key, entries]) => <div className="report-issue-group" key={key}>
          {key && <strong>{quoteName(key, entries[0].quotation ?? key)}</strong>}
          <ul>{[...new Set(entries.map(issueCopy))].map((detail) => <li key={detail}>{detail}</li>)}</ul>
        </div>) : <p>{t("No outstanding clarifications were recorded.")}</p>}
      </section>
      <section className="report-section" aria-labelledby="report-basis-title">
        <h3 id="report-basis-title">{t("Exchange rate and supporting evidence")}</h3>
        <p><strong>{t("Comparison currency")} · {content.result.comparison_currency}</strong></p>
        {conversionIssues.size > 0 && <p>{t("Missing currency conversions prevent comparing some quoted prices.")}</p>}
        {rates.length ? rates.map((rate) => <p key={rate.id ?? rate.base_currency}>
          <strong>{rateText(rate, locale)}</strong> · {t(rateSource(rate))} · {rate.effective_date ?? t("Reference date not supplied")}
        </p>) : <p>{t("No exchange rate was used in this comparison.")}</p>}
        {content.inputs.fx_cross_rates?.map((rate) => <p key={rate.base_currency}>{t("Derived exchange rate")} · {rateText(rate, locale)}</p>)}
        <details><summary>{t("Confirmed requirements and evidence")}</summary>
          {rates.map((rate) => rate.source_note && <p key={rate.id ?? rate.base_currency}>{t("Rate source")} · {rate.source_note}</p>)}
          <ul>{content.inputs.requirements.definition.rules.map((rule) => <li key={rule.id}>{t(rule.label)}</li>)}</ul>
          {content.issues.filter((issue) => issue.code === "RULE_FAIL").map((issue) => <p key={issue.id}>
            {quoteName(issue.quote_revision_id ?? "", issue.quotation ?? "")} · {issueCopy(issue)}
          </p>)}
          {content.inputs.quotes.map((quote) => <section key={quote.revision_id}>
            <h4>{quoteName(quote.revision_id, quote.definition.quotation_label ?? quote.label)}</h4>
            {quote.definition.evidence?.length ? <ul>{quote.definition.evidence.map((item) =>
              <li key={item.id}>{item.page && `${t("Page")} ${item.page} · `}<q>{item.excerpt}</q></li>)}</ul> : <p>{t("No excerpt attached to this quote.")}</p>}
          </section>)}
        </details>
      </section>
      {supplierDrafts.length > 0 && <details>
        <summary>{t("Supplier clarification drafts")}</summary>
        <p>{t("Edit or copy these draft questions. They stay unsent.")}</p>
        {supplierDrafts.map((draft) => <section key={draft.quote_revision_id}>
          <h4>{quoteName(draft.quote_revision_id, draft.quotation)}</h4>
          {draft.questions.map(({ question, index }) => {
            const entry = questions.find((change) => change.quote_revision_id === draft.quote_revision_id && change.index === index);
            const original = locale === "es" ? report.question_translations?.[draft.quote_revision_id]?.[index] ?? question.text : question.text;
            const value = entry?.text ?? original;
            return <div className="report-question" key={index}>
              {report.status === "DRAFT" && !archived ? <label>{t("Question {number} for {quotation}", { number: index + 1, quotation: quoteName(draft.quote_revision_id, draft.quotation) })}
                <textarea rows={2} maxLength={1000} value={value} onChange={(event) => {
                  const text = event.target.value;
                  setQuestions((previous) => {
                    const other = previous.filter((change) => change.quote_revision_id !== draft.quote_revision_id || change.index !== index);
                    return text === original ? other : [...other, { quote_revision_id: draft.quote_revision_id, index, text }];
                  });
                }} />
              </label> : <p>{value}</p>}
              <button type="button" onClick={() => { void navigator.clipboard.writeText(value).then(
                () => setNotice("Question copied."), () => setError("Could not copy automatically. Select the draft text to copy it."),
              ); }}>{t("Copy question")}</button>
            </div>;
          })}
        </section>)}
        {saving === "questions" && <LoadingStatus label={t("Saving draft questions…")} />}
        {questions.length > 0 && <button type="button" disabled={Boolean(saving) || questions.some((entry) => !entry.text.trim())}
          onClick={() => void action("questions", () => api<Report>(`/api/reports/${report.id}`,
            write(csrf, "PATCH", { questions }, report.revision)), "Unsent questions saved.")}>{t("Save draft questions")}</button>}
      </details>}
      {report.status === "DRAFT" && !archived && <form onSubmit={finalize}>
        {content.issues.some((issue) => issue.acknowledge) && <label className="check-label">
          <input type="checkbox" name="findings" required /> {t("I reviewed the open issues and understand they remain in the report.")}
        </label>}
        <details><summary>{t("Add an optional note")}</summary>
          <label>{t("Owner note (optional)")}<textarea name="note" maxLength={1000} /></label>
        </details>
        <p>{t("Saving creates a read-only report version. Downloads become available.")}</p>
        {questions.length > 0 && <p>{t("Save the edited questions before finalizing.")}</p>}
        {saving === "report" && <LoadingStatus label={t("Saving report version…")} />}
        <button disabled={Boolean(saving) || questions.length > 0}>{t("Save report version")}</button>
      </form>}
      {report.status === "FINALIZED" && <section className="report-downloads" aria-labelledby="report-download-title">
        <h3 id="report-download-title">{t("Downloads")}</h3>
        <div className="report-exports">
          <a href={`/api/reports/${report.id}/export?format=markdown&lang=${locale}`}>{t("Download Markdown")}</a>
          <a href={`/api/reports/${report.id}/export?format=json`}>{t("Download JSON")}</a>
        </div>
      </section>}
    </>}
  </section>;
}
