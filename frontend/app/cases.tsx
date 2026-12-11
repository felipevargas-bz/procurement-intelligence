"use client";

import { useLocale } from "./i18n";

import { useEffect, useRef, useState } from "react";
import { Comparison } from "./comparison";
import { ExchangeRates } from "./exchange-rates";
import { Duplicates } from "./duplicates";
import { api, write } from "./client";
import { RequirementEditor, type Preference, type Requirements } from "./requirements-editor";
import { Sources } from "./sources";
import { reviewQueue, type ReviewOffer } from "./review-queue";
import type { IngestionIssue } from "./ingestion-notice";
import { Setup, purchaseExampleLanguage } from "./setup";
import { PrioritiesDialog, formatCapacity } from "./priorities";

interface Case {
  id: string;
  title: string;
  description: string;
  comparison_currency: "USD" | "EUR" | "COP";
  version: number;
  updated_at: string;
  archived: boolean;
  requirement_number: number | null;
}

interface Detail extends Case {
  requirements: Requirements | null;
  requirement_questions: string[];
  unresolved_requirements: string[];
}

interface CasePage {
  items: Case[];
  next_cursor: string | null;
}

const stages = [
  ["case-requirements", "Describe the purchase"],
  ["case-sources", "Add quotes"],
  ["quotation-review", "Review details"],
  ["case-comparison", "Compare and report"],
] as const;
type Stage = typeof stages[number][0];

export function Cases({ csrf }: { csrf: string }) {
  const { t, locale } = useLocale();
  const [page, setPage] = useState<CasePage>();
  const [selected, setSelected] = useState<Detail>();
  const [chosenRate, setChosenRate] = useState<{ caseId: string; id: string }>();
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [quotesVersion, setQuotesVersion] = useState(0);
  const [offerQueue, setOfferQueue] = useState<{ caseId: string; items: ReviewOffer[]; issues: IngestionIssue[] }>();
  const [queueFailure, setQueueFailure] = useState<{ caseId: string; version: number }>();
  const [reviewDirty, setReviewDirty] = useState(false);
  const [reviewCompletion, setReviewCompletion] = useState<string>();
  const [directoryOpen, setDirectoryOpen] = useState(false);
  const [stage, setStage] = useState<Stage>("case-requirements");
  const [evidenceTarget, setEvidenceTarget] = useState<{ caseId: string; id: string; revision?: number; proposal?: string; facts?: boolean; processing?: boolean }>();
  const [directory, setDirectory] = useState<Case[]>();
  const [created, setCreated] = useState<string>();
  const [autoComparison, setAutoComparison] = useState<{ caseId: string; reason: "review" | "priorities" }>();
  const [priorityCase, setPriorityCase] = useState<string>();
  const priorityRequests = useRef(new Map<string, string>());
  const requirementsDisclosure = useRef<HTMLDetailsElement>(null);
  const [directoryLoading, setDirectoryLoading] = useState(false);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams(window.location.search);
    const selectedId = params.get("case");
    const rate = params.get("rate");
    function restoreStage() {
      const hash = window.location.hash.slice(1);
      setDirectoryOpen(hash === "comparisons");
      const stage = stages.find(([id]) => id === hash)?.[0];
      setStage(new URLSearchParams(window.location.search).has("source") && !stage
        ? "quotation-review" : stage ?? "case-requirements");
    }
    restoreStage();
    window.addEventListener("hashchange", restoreStage);
    if (selectedId && rate && (rate === "none" || /^[a-f0-9-]{36}$/.test(rate))) {
      setChosenRate({ caseId: selectedId, id: rate === "none" ? "" : rate });
    }
    api<CasePage>("/api/cases").then(
      (value) => { if (active) setPage(value); },
      (failure: Error) => { if (active) setError(failure.message); },
    );
    if (selectedId && /^[a-f0-9-]{36}$/.test(selectedId)) {
      api<Detail>(`/api/cases/${selectedId}`).then(
        (value) => { if (active) setSelected(value); },
        (failure: Error) => { if (active) setError(failure.message); },
      );
    }
    return () => { active = false; window.removeEventListener("hashchange", restoreStage); };
  }, []);

  const selectedId = selected?.id;
  useEffect(() => {
    if (!selectedId) return;
    const abort = new AbortController();
    void reviewQueue(selectedId, abort.signal)
      .then((queue) => { if (!abort.signal.aborted) setOfferQueue({ caseId: selectedId, ...queue }); })
      .catch((failure: Error) => {
        if (abort.signal.aborted) return;
        setQueueFailure({ caseId: selectedId, version: quotesVersion });
        setError(failure.message);
      });
    return () => abort.abort();
  }, [selectedId, quotesVersion]);

  useEffect(() => {
    if (!reviewDirty) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [reviewDirty]);

  function leaveReview() {
    if (!reviewDirty) return true;
    if (!window.confirm(t("Discard unsaved quotation changes?"))) return false;
    setReviewDirty(false);
    return true;
  }


  async function run(task: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Request failed."));
    } finally {
      setBusy(false);
    }
  }

  async function select(id: string, next?: Stage) {
    const value = await api<Detail>(`/api/cases/${id}`);
    const url = new URL(window.location.href);
    if (url.searchParams.get("case") !== id) {
      url.searchParams.delete("source");
      url.searchParams.delete("revision");
      url.searchParams.delete("quotation");
      url.searchParams.delete("source-view");
      url.searchParams.delete("offset");
      url.searchParams.delete("rate");
      url.hash = "";
    }
    url.searchParams.set("case", id);
    if (next) url.hash = next;
    window.history.replaceState(window.history.state, "", url);
    setSelected(value);
    if (next) setStage(next);
    return value;
  }

  function newCase() {
    if (!leaveReview()) return;
    const url = new URL(window.location.href);
    for (const key of ["case", "source", "revision", "quotation", "source-view", "offset", "rate"]) url.searchParams.delete(key);
    url.hash = "";
    window.history.replaceState(window.history.state, "", url);
    setSelected(undefined);
    setDirectoryOpen(false);
    setStage("case-requirements");
    setError("");
    requestAnimationFrame(() => document.querySelector<HTMLTextAreaElement>(".purchase-setup textarea")?.focus());
  }

  async function refreshCase(id: string) {
    const [detail, listing] = await Promise.all([api<Detail>(`/api/cases/${id}`), api<CasePage>("/api/cases")]);
    setSelected((current) => current?.id === id ? detail : current);
    setPage({ ...listing, items: [detail, ...listing.items.filter((item) => item.id !== detail.id)] });
    setDirectory(undefined);
    setQuotesVersion((value) => value + 1);
  }

  async function saveCurrency(item: Case, value: Case["comparison_currency"]) {
    await api<Case>(`/api/cases/${item.id}`, write(csrf, "PATCH", { comparison_currency: value }, item.version));
    await refreshCase(item.id);
  }

  async function savePriorities(item: Detail, requirements: Requirements, preferences: Preference[]) {
    const path = `/api/cases/${item.id}/requirements`;
    const input = { fields: requirements.fields, rules: requirements.rules, preferences, reason: "Owner confirmed comparison priorities" };
    if (JSON.stringify(preferences) !== JSON.stringify(requirements.preferences)) {
      const identity = JSON.stringify([item.id, item.version, input]);
      const key = priorityRequests.current.get(identity) ?? crypto.randomUUID();
      priorityRequests.current.set(identity, key);
      const request = write(csrf, "POST", input, item.version);
      request.headers.set("Idempotency-Key", key);
      await api(path, request);
      await refreshCase(item.id);
      priorityRequests.current.delete(identity);
      if (stage === "case-comparison") setAutoComparison({ caseId: item.id, reason: "priorities" });
    }
    setPriorityCase(undefined);
  }

  async function openCase(id: string) {
    if (selected?.id !== id && !leaveReview()) return;
    const detail = await select(id);
    changeStage("case-requirements");
    return detail;
  }

  function chooseRate(caseId: string, id: string) {
    setChosenRate({ caseId, id });
    const url = new URL(window.location.href);
    url.searchParams.set("rate", id || "none");
    window.history.replaceState(window.history.state, "", url);
  }

  function changeStage(next: Stage) {
    setDirectoryOpen(false);
    setStage(next);
    const url = new URL(window.location.href);
    url.hash = next;
    window.history.replaceState(window.history.state, "", url);
    requestAnimationFrame(() => document.getElementById("workspace-stage")?.focus());
  }

  async function openDirectory() {
    setDirectoryOpen(true);
    window.history.replaceState(window.history.state, "", "#comparisons");
    requestAnimationFrame(() => document.getElementById("directory-title")?.focus());
    if (directory || directoryLoading) return;
    setDirectoryLoading(true);
    try {
      const records: Case[] = [];
      let cursor: string | null = null;
      do {
        const listing: CasePage = await api<CasePage>(`/api/cases?limit=100${cursor ? `&cursor=${cursor}` : ""}`);
        records.push(...listing.items);
        cursor = listing.next_cursor;
      } while (cursor);
      setDirectory(records);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Request failed.");
    } finally {
      setDirectoryLoading(false);
    }
  }

  useEffect(() => {
    if (directoryOpen && !directory && !directoryLoading) void openDirectory();
    // Refresh after navigation or a saved case change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [directoryOpen, directory]);

  const currentDefinition = selected?.requirements;
  const unresolved = selected?.unresolved_requirements ?? [];
  const questions = selected?.requirement_questions ?? [];
  const opens = unresolved.length > 0;
  const canCompare = Boolean(currentDefinition?.id) && !opens;
  const reviewOffers = offerQueue?.caseId === selected?.id ? offerQueue?.items : undefined;
  const ingestionIssues = offerQueue?.caseId === selected?.id ? offerQueue?.issues : undefined;
  function reviewProcessing(issue: IngestionIssue) {
    if (!selected) return;
    setEvidenceTarget({ caseId: selected.id, id: issue.source_id, revision: issue.source_revision, processing: true });
    changeStage("quotation-review");
  }

  function reviewOffer(offer: ReviewOffer) {
    if (!selected) return;
    setEvidenceTarget({ caseId: selected.id, id: offer.source_id, revision: offer.source_revision,
      proposal: offer.id, facts: true });
    changeStage("quotation-review");
  }
  const requirementQuestions = (items: string[]) => <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>;

  function editRequirements() {
    changeStage("case-requirements");
    if (requirementsDisclosure.current) requirementsDisclosure.current.open = true;
    requestAnimationFrame(() => requirementsDisclosure.current?.querySelector("summary")?.focus());
  }
  const matches = directory?.filter((item) =>
    `${item.title} ${item.description}`.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  function caseRow(item: Case) {
    return <button className="case-link" type="button" disabled={busy} aria-current={selected?.id === item.id || undefined}
      onClick={() => void run(async () => { await openCase(item.id); })}>
      <span>{item.title}</span>
      <small>{item.archived ? t("Archived") : item.requirement_number ? t("Requirements saved") : t("Requirements pending")} · {item.comparison_currency}</small>
    </button>;
  }
  const editor = selected && !selected.archived && (
    <RequirementEditor key={`${selected.id}:${currentDefinition?.number ?? 0}`}
      caseId={selected.id} version={selected.version} current={selected.requirements}
      csrf={csrf} unresolved={unresolved} onPublished={() => refreshCase(selected.id)} />
  );

  return (
    <div className="workbench">
      <aside className="workbench-rail" aria-label={t("Workspace navigation")}>
        <nav className="rail-navigation">
          <a href="#new-comparison" className="rail-new" onClick={(event) => { event.preventDefault(); newCase(); }}>
            <span aria-hidden="true">+</span> {t("New comparison")}
          </a>
          <button type="button" aria-current={directoryOpen ? "page" : undefined}
            onClick={() => void openDirectory()}>{t("Comparisons")}</button>
        </nav>
        <div className="rail-recents">
          <h2>{t("Recent comparisons")}</h2>
          {page?.items.length ? <ul>{page.items.slice(0, 4).map((item) => <li key={item.id}>{caseRow(item)}</li>)}</ul>
            : <p>{t(page ? "No comparisons yet." : "Loading cases…")}</p>}
        </div>
      </aside>
      <div className="workbench-body">
        {error && <p className="workspace-error" role="alert">{t(error)}</p>}
        <section className="directory-page" hidden={!directoryOpen} aria-labelledby="directory-title">
          <h1 id="directory-title" tabIndex={-1}>{t("Comparisons")}</h1>
          <label>{t("Search comparisons")}<input type="search" value={search} onChange={(event) => setSearch(event.target.value)} /></label>
          {directoryLoading && <p role="status">{t("Loading cases…")}</p>}
          {matches?.length === 0 && <p>{t("No comparisons match your search.")}</p>}
          {matches && <ul className="directory-results">{matches.map((item) => <li key={item.id}>{caseRow(item)}</li>)}</ul>}
          {!directoryLoading && !directory && <button type="button" onClick={() => void openDirectory()}>{t("Try again")}</button>}
        </section>
        <div hidden={directoryOpen}>
          <nav className="workbench-breadcrumb" aria-label={t("Breadcrumb")}>
            <button type="button" onClick={() => void openDirectory()}>{t("Comparisons")}</button>
            <span aria-hidden="true">/</span>
            <span>{selected?.title ?? t("New comparison")}</span>
          </nav>
          <h1 className={selected ? "workbench-title" : "visually-hidden"} id="active-case-title">{selected?.title ?? t("Owner workspace")}</h1>
          <nav className="workbench-stages" aria-label={t("Case sections")}>
            {stages.map(([id, label], index) => <button key={id} type="button"
              disabled={!selected && index > 0} aria-current={stage === id ? "step" : undefined}
              onClick={() => changeStage(id)}><span aria-hidden="true">{index + 1}</span>{t(label)}</button>)}
          </nav>
          <div id="workspace-stage" tabIndex={-1} className="workbench-stage">
            {!selected ? <Setup csrf={csrf} onCreated={async (id) => {
              const detail = await select(id, "case-sources");
              setPage((listing) => ({
                items: [detail, ...(listing?.items ?? []).filter((item) => item.id !== detail.id)],
                next_cursor: listing?.next_cursor ?? null,
              }));
              setDirectory(undefined);
              setDirectoryOpen(false);
              setCreated(id);
              requestAnimationFrame(() => document.getElementById("add-title")?.focus());
            }} /> : <>
              <section className="task-sheet" hidden={stage !== "case-requirements"} aria-labelledby="requirements-title">
                <h2 id="requirements-title">{t("Requirements")}</h2>
                {selected.description && <p className="purchase-summary">{selected.description}</p>}
                <p>{t("Comparison currency")} · {selected.comparison_currency}</p>
                {currentDefinition?.rules.length ? <ul className="condition-summary">{currentDefinition.rules.map((rule) => (
                  <li key={rule.id}><strong>{t(rule.label)}</strong><small>{t(rule.mandatory ? "Required" : "Optional")}</small></li>
                ))}</ul> : <p>{t("No mandatory requirements configured.")}</p>}
                {opens && <div className="setup-feedback"><strong>{t("Requirements to clarify")}</strong>{requirementQuestions(unresolved)}</div>}
                {currentDefinition && !opens && <p className="revision-status">{t("Requirements ready")}</p>}
                {!currentDefinition ? editor : editor && <details ref={requirementsDisclosure}><summary>{t("Edit requirements")}</summary>{editor}</details>}
                {!selected.archived && currentDefinition && !opens && <p>
                  <button type="button" className="quiet-button" onClick={() => setPriorityCase(selected.id)}>{t("Change priorities")}</button>
                </p>}
                <details id="case-currency-settings">
                  <summary>{t("Comparison settings")}</summary>
                  {!selected.archived && <label>{t("Compare prices in")}
                    <select value={selected.comparison_currency} disabled={busy} onChange={(event) => {
                      const value = event.target.value as Case["comparison_currency"];
                      void run(() => saveCurrency(selected, value));
                    }}>
                      <option>USD</option><option>EUR</option><option>COP</option>
                    </select>
                  </label>}
                  <button type="button" disabled={busy} onClick={() => void run(async () => {
                    await api<Case>(`/api/cases/${selected.id}`, write(csrf, "PATCH", { archived: !selected.archived }, selected.version));
                    await refreshCase(selected.id);
                  })}>{selected.archived ? t("Reopen comparison") : t("Archive comparison")}</button>
                </details>
              </section>
              <Sources key={selected.id} caseId={selected.id} csrf={csrf} archived={selected.archived}
                stage={stage === "case-sources" ? "add" : stage === "quotation-review" ? "review" : undefined}
                showCreated={created === selected.id}
                setupSummary={<div className="setup-summary">
                  <div className="setup-summary-body">
                    <h3>{t("Purchase requirements")}</h3>
                    {!selected.archived && <button className="quiet-button" type="button" onClick={editRequirements}>{t("Edit requirements")}</button>}
                    <ul>
                      {currentDefinition?.rules.map((rule) => <li key={rule.id}>{rule.operator === "rated_capacity_at_least"
                        ? t("Minimum capacity: {capacity}", { capacity: `${formatCapacity(String(rule.value), locale)} ${rule.unit} ${rule.rating}` })
                        : t(rule.label)}</li>)}
                      {!currentDefinition?.rules.length && <li>{t("No required conditions have been added.")}</li>}
                      {Boolean(currentDefinition?.preferences.length) && <li>{t("Compare {details}", {
                        details: new Intl.ListFormat(locale).format(currentDefinition!.preferences.map(({ field }) => {
                          if (field === "normalized_price" || field === "price") return t("price");
                          if (field === "delivery_days") return t("delivery");
                          return t(currentDefinition!.fields.find((item) => item.key === field)?.label ?? "Additional details");
                        })),
                      })}</li>}
                      {currentDefinition?.fields.some((field) => field.key === "warranty_months") &&
                        !currentDefinition.rules.some((rule) => rule.field === "warranty_months") &&
                        <li>{t("Collect warranty information. No minimum specified.")}</li>}
                    </ul>
                  </div>
                  {opens && <div className="setup-feedback"><strong>{t("Requirements to clarify")}</strong>
                    {requirementQuestions(unresolved)}
                    <p>{t("You can add quotations now. Clarify these requirements before comparing.")}</p>
                  </div>}
                  {questions.length > 0 && <details><summary>{t("Optional questions")}</summary>{requirementQuestions(questions)}</details>}
                </div>}
                reviewOffers={reviewOffers}
                loadingOffers={!reviewOffers && !(queueFailure?.caseId === selected.id && queueFailure.version === quotesVersion)}
                ingestionIssues={ingestionIssues} onProcessing={reviewProcessing}
                onDirty={setReviewDirty} canCompare={canCompare}
                rules={currentDefinition?.rules ?? []}
                onCompare={(saved, compareNow) => {
                  if (saved) setReviewCompletion(selected.id);
                  if (compareNow) setAutoComparison({ caseId: selected.id, reason: "review" });
                  changeStage("case-comparison");
                }} onRequirements={editRequirements}
                currency={selected.comparison_currency}
                rateId={chosenRate?.caseId === selected.id ? chosenRate.id : undefined}
                onRate={(id) => chooseRate(selected.id, id)}
                onReview={() => changeStage("quotation-review")}
                evidenceTarget={evidenceTarget?.caseId === selected.id ? evidenceTarget : undefined}
                duplicates={(sourceId) => <Duplicates caseId={selected.id} csrf={csrf} caseVersion={selected.version}
                  archived={selected.archived} sourceId={sourceId} quotesVersion={quotesVersion}
                  onChanged={() => { void refreshCase(selected.id).catch((failure: Error) => setError(failure.message)); }} />}
                fields={currentDefinition?.fields ?? []}
                onChanged={() => { void refreshCase(selected.id).catch((failure: Error) => setError(failure.message)); }} />
              <section className="decision-stage" hidden={stage !== "case-comparison"} aria-label={t("Compare and report")}>
                {reviewCompletion === selected.id && <p role="status">{t("Data review saved.")}</p>}
                {opens ? <>
                  <h2 id="comparison-title">{t("Compare and report")}</h2>
                  <div className="setup-feedback"><p>{t("Clarify the open requirements before comparing or finalizing.")}</p>
                    <button type="button" onClick={editRequirements}>{t("Review requirements")}</button></div>
                  <ExchangeRates key={selected.id} caseId={selected.id} csrf={csrf} archived={selected.archived}
                    selected={chosenRate?.caseId === selected.id ? chosenRate.id : undefined}
                    onSelect={(id) => chooseRate(selected.id, id)} />
                </> :
                <Comparison key={selected.id} caseId={selected.id} csrf={csrf} archived={selected.archived}
                  rateId={chosenRate?.caseId === selected.id ? chosenRate.id : undefined}
                  requirementsId={currentDefinition?.id} quotesVersion={quotesVersion}
                  currency={selected.comparison_currency} moneyFields={currentDefinition?.fields ?? []} reviewOffers={reviewOffers}
                  hasSavedPreferences={Boolean(currentDefinition?.preferences.length)}
                  requirementsNumber={currentDefinition?.number}
                  onPriorities={() => setPriorityCase(selected.id)}
                  ingestionIssues={ingestionIssues} onProcessing={reviewProcessing}
                  exercise={Boolean(purchaseExampleLanguage(selected.description))}
                  onUseCurrency={(value) => saveCurrency(selected, value)}
                  onRateSelect={(id) => chooseRate(selected.id, id)}
                  autoCompare={stage === "case-comparison" && autoComparison?.caseId === selected.id ? autoComparison.reason : undefined}
                  onAutoHandled={() => setAutoComparison(undefined)}
                  onCurrency={() => {
                    changeStage("case-requirements");
                    requestAnimationFrame(() => {
                      const settings = document.getElementById("case-currency-settings") as HTMLDetailsElement | null;
                      if (settings) { settings.open = true; settings.querySelector("select")?.focus(); }
                    });
                  }}
                  onRequirements={editRequirements} onReviewOffer={reviewOffer}
                  onAdd={() => changeStage("case-sources")} onReview={() => changeStage("quotation-review")}
                  onEvidence={(id, revision, proposal) => {
                    setEvidenceTarget({ caseId: selected.id, id, revision, proposal });
                    changeStage("quotation-review");
                  }} />}
              </section>
              {priorityCase === selected.id && currentDefinition && <PrioritiesDialog key={selected.id}
                fields={currentDefinition.fields} rules={currentDefinition.rules} preferences={currentDefinition.preferences}
                currency={selected.comparison_currency} editing onBack={() => setPriorityCase(undefined)}
                onSave={(preferences) => savePriorities(selected, currentDefinition, preferences)} />}
            </>}
          </div>
        </div>
      </div>
    </div>
  );
}
