"use client";

import { LoadingStatus } from "./loading-status";
import { quotationLabel } from "./quotation-label";
import type { ReviewOffer } from "./review-queue";
import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, api, write } from "./client";
import { businessValue, findingCopy } from "./business-value";
import type { SourceField } from "./field-values";
import { ExchangeRates } from "./exchange-rates";
import { DuplicateLabel, Recommendation, orderedRows, rateText, resultName, resultStatus, type ComparisonResult, type CrossRate, type DeclaredDuplicate, type RateBasis, type RecommendationDecision, type ResultRow } from "./comparison-result";
import { ReportPanel } from "./report";
import { QuotationDetails, type QuotationDetail } from "./quotation-details";
import { IngestionNotice, type IngestionIssue } from "./ingestion-notice";
import { Timeline } from "./timeline";

interface Quote { id: string; revision_id: string; label: string; label_style?: string; source_id: string }
interface Duplicate { id: string; quote_revision_id: string; canonical_quote_revision_id: string; decision: string }
interface Snapshot {
  id: string;
  run_id: string;
  state: string;
  created_at: string;
  outdated?: boolean;
  recommendation?: RecommendationDecision;
  fields?: SourceField[];
  quote_sources?: Record<string, { id: string; revision: number | null; proposal?: string }>;
  quote_details?: Record<string, QuotationDetail[]>;
  requirements_revision?: number;
  fx_snapshot?: RateBasis | null;
  fx_snapshots?: RateBasis[];
  fx_cross_rates?: CrossRate[];
  declared_duplicates?: DeclaredDuplicate[];
  result?: ComparisonResult & {
    rows: (ResultRow & {
      facts?: { field: string; status: string; value: unknown; missing_kind?: string }[];
      rules: { id: string; label: string; status: string }[];
      findings: { code: string; field?: string; detail: string }[];
    })[];
  };
}

const ruleOutcomes: Record<string, string> = {
  PASS: "Meets this requirement", FAIL: "Does not meet this requirement", UNKNOWN: "Not established",
};

const rateProblems = {
  "The selected quotations need more than one currency pair.": "multiple",
  "The selected rate does not cover the required conversion.": "manual",
  "Automatic exchange rates are available only for EUR and USD.": "manual",
  "Exchange rate not found in this case": "manual",
  "Supply an exchange rate that connects the missing currencies.": "manual",
  "Select only one exchange rate per currency pair.": "manual",
} as const;
type RateProblem = { message: string; recovery: "multiple" | "manual" | "retry" };
type AnalysisReceipt = { state: "QUEUED"; resource_id: string } |
  { state: "RATE_PENDING"; run_id: string; fx_snapshot_ids: string[] };
type ComparisonAttempt = { signature: string; keys: Map<string, string>; rateRun?: string; snapshots: string[] };
type Currency = "USD" | "EUR" | "COP";
const exerciseRate = { base_currency: "EUR", quote_currency: "USD", rate: "1.10", effective_date: null };
const exerciseRateNote = "Fictional generator exercise rate.";

function supportsPair(from: string, to: string, rate?: RateBasis) {
  return rate ? (rate.base_currency === from && rate.quote_currency === to) ||
    (rate.base_currency === to && rate.quote_currency === from) : [from, to].includes("EUR") && [from, to].includes("USD");
}

export function Comparison({ caseId, csrf, archived, rateId, requirementsId, quotesVersion, onEvidence,
  reviewOffers, ingestionIssues, onProcessing, currency, moneyFields, hasSavedPreferences, exercise, onRequirements, onReviewOffer, onAdd, onReview, onRateSelect,
  onCurrency, onUseCurrency, autoCompare, onAutoHandled, onPriorities, requirementsNumber }: {
  reviewOffers?: ReviewOffer[]; currency: Currency; moneyFields: SourceField[]; exercise?: boolean;
  hasSavedPreferences: boolean; requirementsNumber?: number; onPriorities: () => void;
  ingestionIssues?: IngestionIssue[]; onProcessing: (issue: IngestionIssue) => void;
  onRequirements: () => void; onReviewOffer: (offer: ReviewOffer) => void; onAdd: () => void; onReview: () => void;
  onRateSelect: (id: string) => void;
  onCurrency: () => void; autoCompare?: "review" | "priorities"; onAutoHandled: () => void;
  onUseCurrency: (value: Currency) => Promise<void>;
  onEvidence: (id: string, revision?: number, proposal?: string) => void;
  caseId: string; csrf: string; archived: boolean; rateId?: string; requirementsId?: string; quotesVersion: number;
}) {
  const { t, locale } = useLocale();
  const root = `/api/cases/${caseId}`;
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [omitted, setOmitted] = useState<string[]>([]);
  const [relations, setRelations] = useState<Duplicate[]>([]);
  const [history, setHistory] = useState<Snapshot[]>([]);
  const [active, setActive] = useState<Snapshot>();
  const activeId = useRef<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [loadingInputs, setLoadingInputs] = useState(true);
  const submission = useRef<AbortController | null>(null);
  const attempt = useRef<ComparisonAttempt | null>(null);
  const [fetchingRate, setFetchingRate] = useState(false);
  const [rateProblem, setRateProblem] = useState<RateProblem>();
  const [manualRequest, setManualRequest] = useState<{ base?: string; quote: string }>();
  const [retryWith, setRetryWith] = useState<string>();
  const [lastSelection, setLastSelection] = useState<string[]>([]);
  const [selectedRate, setSelectedRate] = useState<RateBasis>();
  const [currencySwitch, setCurrencySwitch] = useState<{ currency: Currency; quotes: string[] }>();
  const [exerciseRateChoice, setExerciseRateChoice] = useState<"exercise" | "market">("exercise");
  const [exerciseCop, setExerciseCop] = useState("");
  const [extraRates, setExtraRates] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(false);
  useEffect(() => () => submission.current?.abort(), []);
  useEffect(() => { setRateProblem(undefined); }, [currency]);
  useEffect(() => {
    if (!rateId) return;
    const request = new AbortController();
    void api<RateBasis>(`/api/fx-snapshots/${rateId}`, { signal: request.signal }).then(setSelectedRate).catch(() => {});
    return () => request.abort();
  }, [rateId]);

  async function listings() {
    const [offers, analyses, duplicates] = await Promise.all([
      api<{ items: Quote[] }>(`${root}/quotes`),
      api<{ items: Snapshot[] }>(`${root}/analyses`),
      api<{ decisions: Duplicate[] }>(`${root}/duplicate-decisions`),
    ]);
    setQuotes(offers.items);
    setHistory(analyses.items);
    setRelations(duplicates.decisions);
    return analyses.items;
  }

  useEffect(() => {
    let active = true;
    setLoadingInputs(true);
    void listings().then(async (items) => {
      const identity = activeId.current ?? items.find((entry) => entry.state === "SUCCEEDED")?.id;
      if (!identity) return;
      const saved = await api<Snapshot>(`/api/analyses/${identity}`);
      if (active && (!activeId.current || activeId.current === identity)) {
        activeId.current = identity;
        setActive(saved);
      }
    }).catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoadingInputs(false); });
    return () => { active = false; };
    // The current case supplies the authorized collection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [root, quotesVersion]);

  const pending = (reviewOffers ?? []).filter((offer) => offer.status !== "reviewed" && offer.status !== "duplicate");
  const selectedQuotes = quotes.filter((quote) => !omitted.includes(quote.revision_id));
  const selectedIds = new Set(selectedQuotes.map((quote) => quote.revision_id));
  const monetaryKeys = new Set(moneyFields.filter((field) => field.type === "money").map((field) => field.key));
  const priceCurrencies = new Set<string>();
  for (const offer of reviewOffers ?? []) {
    if (offer.status !== "reviewed" || !offer.quote_revision_id || !selectedIds.has(offer.quote_revision_id)) continue;
    for (const fact of offer.facts ?? []) {
      const value = fact.value;
      if (monetaryKeys.has(fact.field) && fact.status === "KNOWN" && value && typeof value === "object"
        && "currency" in value && typeof value.currency === "string") priceCurrencies.add(value.currency);
    }
  }
  const foreignCurrencies = [...priceCurrencies].filter((from) => from !== currency);
  const ownerRate = selectedRate?.id === rateId ? selectedRate : undefined;
  const shownProblem = rateProblem;
  const needsNoRate = priceCurrencies.size > 0 && !foreignCurrencies.length;
  const chooseExerciseRate = exercise && !rateId && !extraRates.length && foreignCurrencies.length > 0;
  const involvesCop = foreignCurrencies.length > 0 && (currency === "COP" || foreignCurrencies.includes("COP"));
  const copAnchor = exerciseCop.trim().replace(",", ".");
  const needsAnchor = chooseExerciseRate && exerciseRateChoice === "exercise" && involvesCop;
  const missingAnchor = needsAnchor && (!/^(?:0|[1-9]\d{0,17})(?:\.\d{1,8})?$/.test(copAnchor) || !/[1-9]/.test(copAnchor));
  const canFetchRate = !shownProblem && !rateId && foreignCurrencies.length > 0 && !chooseExerciseRate;
  const recommendation = shownProblem && shownProblem.recovery !== "retry"
    ? (["USD", "EUR", "COP"] as const).find((candidate) => {
      if (candidate === currency || !priceCurrencies.has(candidate)) return false;
      const conversions = [...priceCurrencies].filter((from) => from !== candidate);
      return !conversions.length || (conversions.length === 1 && (!rateId || ownerRate)
        && supportsPair(conversions[0], candidate, ownerRate));
    }) : undefined;
  const names = new Intl.DisplayNames(locale, { type: "currency" });
  const currencyName = (value: Currency) => `${names.of(value) ?? value} (${value})`;

  async function useRecommendedCurrency(value: Currency) {
    if (busy || submission.current) return;
    setBusy(true);
    setError("");
    try {
      await onUseCurrency(value);
      setCurrencySwitch({ currency: value, quotes: selectedQuotes.map((quote) => quote.revision_id) });
      focusScreen("comparison-currency-message");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Comparison currency could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  function openManualRate() {
    const details = document.getElementById("comparison-exchange-rates") as HTMLDetailsElement | null;
    if (details) {
      details.open = true;
      setManualRequest({ base: foreignCurrencies[0], quote: currency });
      details.querySelector<HTMLElement>("#rate-mode")?.focus();
    }
  }

  async function open(id: string) {
    activeId.current = id;
    const snapshot = await api<Snapshot>(`/api/analyses/${id}`);
    if (activeId.current === id) setActive(snapshot);
  }

  async function runComparison(selected: string[], reuseRates = false) {
    if (submission.current) return;
    if (missingAnchor) {
      focusScreen("exercise-cop-rate");
      return;
    }
    if (!selected.length) {
      setError("Select at least one confirmed quotation.");
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    submission.current = controller;
    setLastSelection(selected);
    setBusy(true);
    setError("");
    setRateProblem(undefined);
    let resolving = false;
    try {
      const groups = await api<{ decisions: Duplicate[] }>(`${root}/duplicate-decisions`, { signal });
      const choice = chooseExerciseRate ? exerciseRateChoice : undefined;
      const saved = reuseRates && rateId === undefined && !extraRates.length && active?.result?.comparison_currency === currency
        ? active.fx_snapshots ?? (active.fx_snapshot ? [active.fx_snapshot] : []) : [];
      const pickedRates = [...new Set([...(rateId ? [rateId] : []), ...extraRates, ...saved.flatMap((rate) => rate.id ? [rate.id] : [])])].sort();
      const payload = {
        quote_revision_ids: [...selected].sort(),
        requirements_revision_id: requirementsId,
        fx_policy: saved.length ? "automatic" : choice === "market" ? "market" : choice === "exercise" ? "provided" : "automatic",
        duplicate_decision_ids: groups.decisions.filter((entry) =>
          selected.includes(entry.quote_revision_id) && selected.includes(entry.canonical_quote_revision_id)).map((entry) => entry.id).sort(),
      };
      const signature = JSON.stringify([currency, payload, pickedRates, needsAnchor ? copAnchor : null]);
      const current: ComparisonAttempt = attempt.current?.signature === signature ? attempt.current : {
        signature, keys: new Map(), snapshots: pickedRates,
      };
      attempt.current = current;
      const send = () => {
        const ids = [...new Set(current.snapshots)].sort();
        const step = ids.join(",");
        const key = current.keys.get(step) ?? crypto.randomUUID();
        current.keys.set(step, key);
        const request = write(csrf, "POST", { ...payload, fx_snapshot_ids: ids });
        request.headers.set("Idempotency-Key", key);
        return api<AnalysisReceipt>(`${root}/analyses`, { ...request, signal });
      };
      async function saveExerciseRate(rate: typeof exerciseRate) {
        const provided = write(csrf, "POST", { ...rate, mode: "PROVIDED", source_note: exerciseRateNote });
        provided.headers.set("Idempotency-Key", `exercise-rate-${caseId}-${rate.base_currency}-${rate.rate}`);
        current.snapshots.push((await api<{ id: string }>(`${root}/fx-snapshots`, { ...provided, signal })).id);
      }
      if (choice === "exercise" && needsAnchor && !current.snapshots.length) {
        await saveExerciseRate({ ...exerciseRate, base_currency: "USD", quote_currency: "COP", rate: copAnchor });
      }
      let usedFallback = false;
      let receipt: AnalysisReceipt;
      for (;;) {
        if (current.rateRun) {
          resolving = true;
          setFetchingRate(true);
          const deadline = Date.now() + 90000;
          while (current.rateRun && Date.now() < deadline) {
            const run = await api<{ state: string; result_ref: string | null }>(`/api/runs/${current.rateRun}`, { signal });
            if (run.state === "SUCCEEDED" && run.result_ref) {
              current.snapshots.push(run.result_ref);
              current.rateRun = undefined;
              break;
            }
            if (!["QUEUED", "RUNNING", "WAITING_RETRY"].includes(run.state)) {
              current.keys.clear();
              current.rateRun = undefined;
              throw new Error("The exchange rate could not be retrieved.");
            }
            await new Promise((resolve) => setTimeout(resolve, 1000));
          }
          if (current.rateRun) throw new Error("The exchange rate is still being retrieved.");
        }
        try {
          receipt = await send();
        } catch (failure) {
          if (choice !== "exercise" || usedFallback || !(failure instanceof ApiError) ||
            failure.status !== 409 || failure.message !== "Supply an exchange rate that connects the missing currencies.") throw failure;
          await saveExerciseRate(exerciseRate);
          usedFallback = true;
          continue;
        }
        if (receipt.state === "QUEUED") break;
        current.snapshots = receipt.fx_snapshot_ids;
        current.rateRun = receipt.run_id;
      }
      setFetchingRate(false);
      await open(receipt.resource_id);
      await listings();
      attempt.current = null;
    } catch (failure) {
      if (signal.aborted) return;
      const message = failure instanceof Error ? failure.message : "Comparison could not start.";
      const recovery = rateProblems[message as keyof typeof rateProblems];
      if (recovery || resolving || failure instanceof ApiError && failure.status === 429) {
        setRateProblem({ message, recovery: recovery ?? "retry" });
      } else setError(message);
    } finally {
      if (!signal.aborted) {
        submission.current = null;
        setBusy(false);
        setFetchingRate(false);
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void runComparison(new FormData(event.currentTarget).getAll("quote").map(String));
  }

  useEffect(() => {
    if (!currencySwitch || currencySwitch.currency !== currency || busy) return;
    setCurrencySwitch(undefined);
    if (requirementsId) void runComparison(currencySwitch.quotes);
    // Continue only after the owner's accepted currency is saved.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currencySwitch, currency, busy, requirementsId]);

  useEffect(() => {
    if (retryWith === undefined || retryWith !== (rateId ?? "") || busy) return;
    setRetryWith(undefined);
    void runComparison(lastSelection.length ? lastSelection : selectedQuotes.map((quote) => quote.revision_id));
    // A recovery selection is applied to the same confirmed quotations.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [retryWith, rateId, busy]);

  useEffect(() => {
    if (!autoCompare || busy || !reviewOffers || loadingInputs) return;
    if (!quotes.length) {
      if (autoCompare === "priorities") onAutoHandled();
      return;
    }
    if (autoCompare === "review" && pending.length) return;
    const ids = new Set(quotes.map((quote) => quote.revision_id));
    if (reviewOffers.some((offer) => offer.quote_revision_id && ["reviewed", "duplicate"].includes(offer.status)
      && !ids.has(offer.quote_revision_id))) return;
    onAutoHandled();
    if (requirementsId && !archived) {
      void runComparison(quotes.filter((quote) => !omitted.includes(quote.revision_id)).map((quote) => quote.revision_id),
        autoCompare === "priorities");
    }
    // Wait for the current saved quotations and the selected rate.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoCompare, reviewOffers, quotes, rateId, requirementsId, busy, loadingInputs]);

  const result = active?.result;
  const candidateId = result?.preliminary_candidate;
  const savedRate = active?.fx_snapshot;
  const savedRates = active?.fx_snapshots ?? (savedRate ? [savedRate] : []);
  const rateChanged = Boolean(savedRates.length && rateId && !savedRates.some((rate) => rate.id === rateId));

  function focusScreen(id: string) {
    requestAnimationFrame(() => document.getElementById(id)?.focus());
  }

  function openReport() {
    setPreview(true);
    focusScreen("comparison-report-title");
  }

  function backToComparison() {
    setPreview(false);
    focusScreen("view-comparison-report");
  }
  const fields = active?.fields ?? [];
  const duplicates = new Set(relations.filter((item) => item.decision === "CONFIRM").map((item) => item.quote_revision_id));
  const unique = quotes.filter((quote) => !duplicates.has(quote.revision_id)).length;
  const original = fields.find((field) => field.key === "price") ?? (
    fields.filter((field) => field.type === "money").length === 1 ? fields.find((field) => field.type === "money") : undefined
  );
  const delivery = fields.find((field) => field.key === "delivery_days" || /^(?:days?|d[ií]as?)$/i.test(field.unit ?? "") && /deliver|entrega/i.test(field.label));
  const warranty = fields.find((field) => field.key === "warranty_months" || /warranty|garant[ií]a/i.test(field.label));
  const capacity = fields.find((field) => field.type === "rated_capacity");
  const otherFields = fields.filter((field) => ![original, delivery, warranty, capacity].includes(field));
  const coverage = result?.ingestion_issues?.length ? result.ingestion_issues : ingestionIssues;
  const decision = active?.recommendation ?? result?.recommendation;
  function value(row: NonNullable<Snapshot["result"]>["rows"][number], field: SourceField | undefined) {
    if (!field || row.compliance === "DUPLICATE") return t("Not counted");
    const fact = row.facts?.find((entry) => entry.field === field.key);
    if (fact?.status === "CONFLICT") return t("Conflicting readings");
    if (fact?.missing_kind === "NOT_EXTRACTED") return t("Not extracted");
    if (fact?.missing_kind === "UNREADABLE") return t("Unreadable");
    if (fact?.missing_kind === "UNRESOLVED") return t("Needs clarification");
    if (field === warranty && fact?.value == null) return t("Warranty not stated");
    if ((field === delivery || field === warranty) && typeof fact?.value === "number") {
      const unit = field.unit ?? "";
      if (/^(?:days?|d[ií]as?)$/i.test(unit)) {
        return t(fact.value === 1 ? "{count} day" : "{count} days", { count: fact.value.toLocaleString(locale) });
      }
      if (/^(?:months?|mes(?:es)?)$/i.test(unit)) {
        return t(fact.value === 1 ? "{count} month" : "{count} months", { count: fact.value.toLocaleString(locale) });
      }
    }
    return businessValue(fact?.value, field, locale);
  }
  function evidenceAction(row: NonNullable<Snapshot["result"]>["rows"][number]) {
    const source = active?.quote_sources?.[row.quote_revision_id];
    return source && <button className="evidence-link" type="button"
      onClick={() => onEvidence(source.id, source.revision ?? undefined, source.proposal)}>
      {t("View evidence for {quotation}", { quotation: quotationLabel(locale, row.label, row.label_style) })}
    </button>;
  }

  return (
    <section className="comparison-panel" aria-label={t("Comparison")}>
      <div hidden={preview}>
      {result ? <header className="comparison-lead">
        <div><Recommendation result={result} decision={decision} title="comparison-result-title" /></div>
        <button id="view-comparison-report" type="button" onClick={openReport}>{t("View report")}</button>
      </header> : <h2>{t("Compare and report")}</h2>}
      {error && <p role="alert">{t(error)}</p>}
      <IngestionNotice issues={coverage} onOpen={onProcessing} />
      {!archived && requirementsId && <div className="source-actions">
        {!hasSavedPreferences && !decision && <p>{t("Choose priorities to recommend an eligible quotation.")}</p>}
        <button type="button" className="quiet-button" disabled={busy} onClick={onPriorities}>
          {t(hasSavedPreferences ? "Change priorities" : "Choose priorities")}
        </button>
      </div>}
      {result?.comparison_currency && result.comparison_currency !== currency && <p className="comparison-stale">
        {t("Currency of the saved result")} · {result.comparison_currency}
      </p>}
      {(!shownProblem || shownProblem.recovery === "retry") && <div className="comparison-currency">
        <div>
          <p id="comparison-currency-message" tabIndex={-1}>{t("We’ll compare prices in {currency}, the currency you chose for this comparison.",
            { currency: currencyName(currency) })}</p>
          {canFetchRate && !fetchingRate && <p>{t("If needed, we’ll fetch the official rates for the currencies involved.")}</p>}
        </div>
        {!archived && !shownProblem && <button type="button" className="quiet-button" disabled={busy} onClick={onCurrency}>{t("Change comparison currency")}</button>}
      </div>}
      {((!needsNoRate && shownProblem?.recovery !== "multiple") || savedRate) && <ExchangeRates caseId={caseId} csrf={csrf} archived={archived} disabled={busy} selected={rateId} basis={savedRate ?? undefined}
        applied={savedRates} crosses={active?.fx_cross_rates} extraIds={extraRates}
        onExtra={(ids) => { setExtraRates(ids); setRateProblem(undefined); }}
        manualRequest={manualRequest} onSelect={(id) => {
          if (shownProblem && id !== (rateId ?? "")) setRetryWith(id);
          onRateSelect(id);
        }} />}
      {fetchingRate ? <LoadingStatus label={t("Retrieving exchange rate…")} />
        : busy && submission.current ? <LoadingStatus label={t("Comparing quotations…")} />
        : loadingInputs && !active && <LoadingStatus label={t("Loading comparison inputs…")} />}
      {chooseExerciseRate && !archived && <div className="comparison-exercise-rate">
        <label>
        {t("For this exercise, use fictional rates or choose updated official rates.")}
        <select aria-label={t("Rate for the exercise")} value={exerciseRateChoice} disabled={busy}
          onChange={(event) => {
            setExerciseRateChoice(event.target.value === "market" ? "market" : "exercise");
            setRateProblem(undefined);
          }}>
          <option value="exercise">{t("Fictional exercise rate · {rate}", { rate: rateText(exerciseRate, locale) })}</option>
          <option value="market">{t("Updated official rates")}</option>
        </select>
        </label>
        {needsAnchor && <label>{t("Fictional exchange rate: COP per USD")}
          <input id="exercise-cop-rate" type="text" inputMode="decimal" value={exerciseCop} disabled={busy}
            onChange={(event) => setExerciseCop(event.target.value)} />
          <small>{t("The exercise supplies EUR/USD. Enter COP per USD to calculate EUR/COP without market rates.")}</small>
        </label>}
      </div>}
      {shownProblem && <section className="review-prerequisite comparison-conversions" data-warning={shownProblem.recovery !== "retry"}
        aria-label={t("Currency conversions needed")}>
        {shownProblem.recovery === "retry" ? <p role="alert">{t(shownProblem.message)}</p> : <div role="status">
          <strong>{t("Selected currency: {currency}", { currency: currencyName(currency) })}</strong>
          <p>{t(shownProblem.recovery === "multiple" ? "The available rates can’t convert all these prices to {currency}."
            : shownProblem.message === "Supply an exchange rate that connects the missing currencies."
              || shownProblem.message === "Select only one exchange rate per currency pair."
              ? shownProblem.message : "The selected rate can’t convert these prices to {currency}.", { currency })}</p>
          {recommendation && <p>{t("You can compare all the selected quotations in {currency}.", { currency: currencyName(recommendation) })}</p>}
        </div>}
        {!archived && <div className="source-actions">
          {recommendation && requirementsId && <button disabled={busy} onClick={() => void useRecommendedCurrency(recommendation)}>
            {t("Compare in {currency}", { currency: recommendation })}
          </button>}
          {shownProblem.recovery === "retry" && <button type="button" disabled={busy} onClick={() => void runComparison(lastSelection)}>{t("Retry comparison")}</button>}
          {shownProblem.recovery !== "multiple" && <button type="button" disabled={busy} onClick={openManualRate}>{t("Enter a manual rate")}</button>}
          {shownProblem.recovery === "multiple" && !recommendation && <button type="button" onClick={() => {
            const inputs = document.getElementById("comparison-inputs") as HTMLDetailsElement | null;
            if (inputs) { inputs.open = true; inputs.querySelector("input")?.focus(); }
          }}>{t("Choose quotations")}</button>}
          <button type="button" disabled={busy} onClick={onCurrency}>{t("Change comparison currency")}</button>
        </div>}
      </section>}
      {!archived && quotes.length > 0 && requirementsId && !shownProblem && <div className="source-actions">
        <button type="submit" form="comparison-selection" disabled={busy || missingAnchor}>{t("Compare quotations")}</button>
      </div>}
      {active && <>
        {(active.outdated || (active.requirements_revision && active.requirements_revision !== requirementsNumber) || rateChanged || (result?.comparison_currency && result.comparison_currency !== currency)) && <p className="comparison-stale">
          {t("This comparison shows saved inputs. Run a new comparison to use the current selection.")}
        </p>}
        {active.state !== "SUCCEEDED" && <Timeline key={active.run_id} id={active.run_id} initial={active.state} csrf={csrf}
          onSettled={() => { void open(active.id).then(listings).catch((failure: Error) => setError(failure.message)); }} />}
        {result && <section className="comparison-results" aria-labelledby="comparison-table-title">
          <div className="comparison-section-heading">
            <h3 id="comparison-table-title">{t("Quotation comparison")}</h3>
            <p>{t("{count} unique quotations.", { count: result.unique_quote_count })}</p>
            {result.quotation_count !== undefined && <p>{t("Quotations: {total} · Duplicates: {duplicates} · Meets requirements: {eligible}",
              { total: result.quotation_count, duplicates: result.duplicate_count ?? 0, eligible: result.compliant_quote_count ?? 0 })}</p>}
          </div>
          <div className="table-scroll comparison-table" role="region" aria-label={t("Quotation results")} tabIndex={0}>
            <table role="table">
              <thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">{t("Quotation")}</th>
                <th role="columnheader" scope="col">{t("Requirements")}</th>
                <th role="columnheader" scope="col" className="amount">{t("Comparable price")}</th>
                {delivery && <th role="columnheader" scope="col">{t("Delivery")}</th>}
                {warranty && <th role="columnheader" scope="col">{t("Warranty")}</th>}
                <th role="columnheader" scope="col">{t("Details")}</th></tr></thead>
              <tbody role="rowgroup">{orderedRows(result).map((row) => row.compliance === "DUPLICATE" ? <tr className="duplicate-result" role="row" key={row.quote_revision_id}>
                <th role="rowheader" scope="row">{resultName(locale, row)}</th>
                <td role="cell" colSpan={3 + Number(Boolean(delivery)) + Number(Boolean(warranty))}>
                  <p className="duplicate-label"><DuplicateLabel row={row} rows={result.rows} /></p>
                  {row.normalized_price && <p>{t("Comparable price")} · {businessValue(row.normalized_price, undefined, locale)}</p>}
                  {evidenceAction(row)}
                </td>
              </tr> : <tr className={row.quote_revision_id === candidateId ? "recommended-result" : undefined} role="row" key={row.quote_revision_id}>
                <th role="rowheader" scope="row">{resultName(locale, row)}
                  {row.quote_revision_id === candidateId && <small className="recommendation-label">{t("Preliminary recommendation")}</small>}
                </th>
                <td role="cell"><span className="mobile-cell-label" aria-hidden="true">{t("Requirements")}</span>
                  <span className="outcome" data-outcome={row.compliance}>{t(resultStatus[row.compliance] ?? row.compliance)}</span>
                  {capacity && <p>{value(row, capacity)}</p>}
                </td>
                <td role="cell" className="amount"><span className="mobile-cell-label" aria-hidden="true">{t("Comparable price")}</span>
                  <strong>{row.normalized_price ? businessValue(row.normalized_price, undefined, locale) : t("Unavailable")}</strong>
                  {original && (!row.normalized_price || (row.facts?.find((fact) => fact.field === original.key)?.value as
                    { currency?: string } | undefined)?.currency !== row.normalized_price.currency) &&
                    <p>{t("Quoted:")} {value(row, original)}</p>}
                </td>
                {delivery && <td role="cell"><span className="mobile-cell-label" aria-hidden="true">{t("Delivery")}</span>{value(row, delivery)}</td>}
                {warranty && <td role="cell"><span className="mobile-cell-label" aria-hidden="true">{t("Warranty")}</span>{value(row, warranty)}</td>}
                <td role="cell" className="comparison-row-details"><details>
                  <summary aria-label={t("Details for {quotation}", { quotation: resultName(locale, row) })}>{t("Details")}</summary>
                  {otherFields.some((field) => row.facts?.some((fact) => fact.field === field.key && fact.status === "KNOWN")) && <dl>
                    {otherFields.filter((field) => row.facts?.some((fact) => fact.field === field.key && fact.status === "KNOWN"))
                      .map((field) => <div key={field.key}><dt>{t(field.label)}</dt><dd>{value(row, field)}</dd></div>)}
                  </dl>}
                  <QuotationDetails details={active.quote_details?.[row.quote_revision_id]} />
                  {row.rules.length > 0 && <ul>{row.rules.map((rule) =>
                    <li key={rule.id}>{t(rule.label)} · {t(ruleOutcomes[rule.status] ?? "Needs review")}</li>)}</ul>}
                  {row.findings.length > 0 && <ul>{row.findings.map((finding, index) =>
                    <li key={index}>{findingCopy(finding, fields, locale)}</li>)}</ul>}
                  {evidenceAction(row)}
                </details></td>
              </tr>)}{active.declared_duplicates?.map((copy) => <tr role="row" className="duplicate-result" key={copy.evidence.id}>
                <th role="rowheader" scope="row">{t("Quotation {label}", { label: copy.label })}</th>
                <td role="cell" colSpan={3 + Number(Boolean(delivery)) + Number(Boolean(warranty))}>
                  <p>{t("Duplicate of quotation {quotation}", { quotation: copy.target })}</p>
                  <q>{copy.evidence.excerpt}</q>
                </td>
              </tr>)}</tbody>
            </table>
          </div>
        </section>}
      </>}
      <details id="comparison-inputs" className="task-sheet comparison-inputs" open={!active}>
        <summary>{t("Comparison inputs and history")}</summary>
      {quotes.length > 0 && <p>{t(unique === 1 ? "{count} unique quotation ready. Only confirmed quotations selected below are included." : "{count} unique quotations ready. Only confirmed quotations selected below are included.", { count: unique })}</p>}
      {!requirementsId && <div className="review-prerequisite">
        <p>{t("Choose the requirements this comparison should use.")}</p>
        <button type="button" onClick={onRequirements}>{t("Review requirements")}</button>
      </div>}
      {pending.length > 0 && <div className="review-prerequisite">
        <p>{t(quotes.length ? "You can compare reviewed data now. The latest drafts below still need review."
          : "Review at least one quotation to start the comparison.")}</p>
        <ul>{pending.map((offer) => <li key={offer.id}>
          <button type="button" className="quiet-button" onClick={() => onReviewOffer(offer)}>
            {t("Review {quotation}", { quotation: quotationLabel(locale, offer.label, offer.label_style) })}
          </button>
          {offer.status === "stale" && <small>{t("Needs a current draft")}</small>}
        </li>)}</ul>
      </div>}
      {!loadingInputs && !error && !quotes.length && !pending.length && <div className="review-prerequisite">
        <p>{t("Add a quotation and check its data before comparing.")}</p>
        <div className="setup-actions">
          <button type="button" onClick={onAdd}>{t("Add quotations")}</button>
          <button type="button" className="quiet-button" onClick={onReview}>{t("Review details")}</button>
        </div>
      </div>}
      {!archived && quotes.length > 0 && requirementsId &&
        <form id="comparison-selection" action={`${root}/analyses`} method="post" onSubmit={submit}>
          <fieldset disabled={busy}>
            <legend>{t("Confirmed quotations to compare")}</legend>
            {quotes.map((quote) => <label key={quote.revision_id}>
              <input type="checkbox" name="quote" value={quote.revision_id} checked={!omitted.includes(quote.revision_id)}
                onChange={(event) => { const checked = event.target.checked;
                  setRateProblem(undefined);
                  setOmitted((current) => checked ? current.filter((id) => id !== quote.revision_id) : [...current, quote.revision_id]);
                }} /> {quotationLabel(locale, quote.label, quote.label_style)}
            </label>)}
          </fieldset>
        </form>}
      {history.length > 0 && <label>
        {t("Saved comparison")}
        <select value={active?.id ?? ""} onChange={(event) => {
          if (event.target.value) void open(event.target.value).catch((failure: Error) => setError(failure.message));
        }}>
          <option value="">{t("Select comparison")}</option>
          {history.map((item) => <option key={item.id} value={item.id}>
            {new Date(item.created_at).toLocaleString(locale)} · {t(item.state.toLowerCase())}
          </option>)}
        </select>
      </label>}
      </details>
      </div>
      {result && <ReportPanel key={active.id} analysisId={active.id} csrf={csrf} archived={archived} onProcessing={onProcessing}
        open={preview} onBack={backToComparison} declaredDuplicates={active.declared_duplicates} />}
    </section>
  );
}
