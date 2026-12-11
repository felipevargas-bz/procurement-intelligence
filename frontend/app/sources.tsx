"use client";

import { LoadingStatus } from "./loading-status";
import { useLocale } from "./i18n";

import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { api, write } from "./client";
import { Fields, captureFields, type SourceField } from "./field-values";
export type { SourceField } from "./field-values";
import { Assistant } from "./assistant";
import { ProposalReview, type ReviewContext, type ReviewEvidence } from "./proposal-review";
import { Timeline } from "./timeline";
import { PastedResult, type Extraction, type Offer, type TextEvidence } from "./pasted-result";
import { quotationLabel, sourceLabel } from "./quotation-label";
import { type ReviewOffer } from "./review-queue";
import type { Rule } from "./requirements-editor";
import { businessValue } from "./business-value";
import { QuotationDetails } from "./quotation-details";
import { IngestionNotice, type IngestionIssue } from "./ingestion-notice";

interface Item {
  id: string;
  label: string;
  kind: "MANUAL_TEXT" | "FORM" | "FILE";
  scan_state: string;
  current_revision: number;
  label_key?: string | null;
  pending_count?: number;
}

interface View extends Omit<Item, "scan_state"> {
  revision: { number: number; reason: string; content_hash: string; scan_state: string; size_bytes: number };
  text: string;
  matching_sources: { id: string; label: string }[];
  text_offset: number;
  next_offset: number | null;
  runs: { id: string; state: string; result_ref: string | null }[];
  proposals: Offer[];
  extraction?: Extraction | null;
  document: { pages: { page: number; start: number; end: number; method: string; preview_available: boolean }[] } | null;
}

interface SourcePage {
  items: Item[];
  next_cursor: string | null;
}

interface Receipt {
  resource_id?: string;
  source_id?: string;
}

function snapshotUrl(caseId: string, id: string, revision?: number, offset?: number) {
  const query = new URLSearchParams({ case_id: caseId });
  if (revision !== undefined) query.set("revision", String(revision));
  if (offset !== undefined) query.set("offset", String(offset));
  return `/api/sources/${id}?${query}`;
}

export function Sources({ caseId, csrf, archived, fields, onChanged, stage, onReview, duplicates, evidenceTarget, setupSummary, showCreated, currency, rateId, onRate, reviewOffers, loadingOffers, ingestionIssues, onProcessing, onDirty, onCompare, onRequirements, canCompare, rules }: {
  setupSummary?: ReactNode;
  showCreated?: boolean;
  reviewOffers?: ReviewOffer[];
  loadingOffers: boolean;
  onDirty: (value: boolean) => void;
  ingestionIssues?: IngestionIssue[]; onProcessing: (issue: IngestionIssue) => void;
  onCompare: (saved?: boolean, compareNow?: boolean) => void; onRequirements: () => void; canCompare: boolean; rules: Rule[];
  currency: string; rateId?: string; onRate: (id: string) => void;
  evidenceTarget?: { id: string; revision?: number; proposal?: string; facts?: boolean; processing?: boolean };
  stage?: "add" | "review"; onReview: () => void; duplicates: (sourceId?: string) => ReactNode;
  caseId: string; csrf: string; archived: boolean; fields: SourceField[]; onChanged: () => void;
}) {
  const { t, locale } = useLocale();
  const root = `/api/cases/${caseId}/sources`;
  const [items, setItems] = useState<SourcePage>();
  const [selection, setSelection] = useState<View>();
  const [reviewView, setReviewView] = useState<"facts" | "evidence">("facts");
  const [confirmed, setConfirmed] = useState<string[]>([]);
  const [highlight, setHighlight] = useState<ReviewEvidence>();
  const [reviewContext, setReviewContext] = useState<ReviewContext>();
  const [evidenceSnapshot, setEvidenceSnapshot] = useState<View>();
  const [fullText, setFullText] = useState(false);
  const [reviewed, setReviewed] = useState<string[]>([]);
  const [reviewNotice, setReviewNotice] = useState("");
  const dirty = useRef(false);
  const [preview, setPreview] = useState(1);
  const [proposalId, setProposalId] = useState<string>();
  const [mode, setMode] = useState<"text" | "form" | "upload">("text");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [savingSource, setSavingSource] = useState(false);
  const [pendingAction, setPendingAction] = useState("");
  const textAttempt = useRef<{ input: string; key: string } | undefined>(undefined);
  const entryForm = useRef<HTMLFormElement>(null);
  const sourceView = useRef<string | undefined>(undefined);
  const [submitted, setSubmitted] = useState<View[]>([]);
  const batchKeys = useRef(new Map<string, string>());
  const processingTools = useRef<HTMLDetailsElement>(null);
  const [batchSaved, setBatchSaved] = useState<string[]>([]);
  const [batchNotice, setBatchNotice] = useState("");
  const [correction, setCorrection] = useState<{ id: string; sequence: number }>();
  const correctionSequence = useRef(0);

  useEffect(() => {
    let active = true;
    api<SourcePage>(root).then(
      (value) => { if (active) setItems(value); },
      (failure: Error) => { if (active) setError(failure.message); },
    );
    const params = new URLSearchParams(window.location.search);
    const saved = params.get("source");
    if (saved && params.get("case") === caseId && /^[a-f0-9-]{36}$/.test(saved)) {
      const revision = params.has("revision") ? Number(params.get("revision")) : undefined;
      const offset = params.has("offset") ? Number(params.get("offset")) : undefined;
      api<View>(snapshotUrl(caseId, saved, revision, offset)).then(
        (value) => {
          if (!active) return;
          sourceView.current = value.id;
          setSelection(value);
          const quote = params.get("quotation");
          if (value.proposals.some((item) => item.id === quote)) setProposalId(quote!);
          if (params.get("source-view") === "evidence") setReviewView("evidence");
        },
        (failure: Error) => { if (active) setError(failure.message); },
      );
    }
    return () => { active = false; };
  }, [caseId, root]);

  useEffect(() => {
    if (stage) void refreshConfirmed().catch(() => {});
  }, [stage, caseId]);

  async function refreshConfirmed() {
    const result = await api<{ items: { source_id: string }[] }>(`/api/cases/${caseId}/quotes`);
    setConfirmed(result.items.map((item) => item.source_id));
  }

  async function run(action: () => Promise<unknown>, status = "") {
    if (busy) return;
    setBusy(true);
    setPendingAction(status);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Source request failed."));
    } finally {
      setBusy(false);
      setPendingAction("");
    }
  }

  async function view(id: string, revision?: number, offset?: number, refreshOnly = false) {
    const snapshot = await api<View>(snapshotUrl(caseId, id, revision, offset));
    const url = new URL(window.location.href);
    if (url.searchParams.get("case") !== caseId || (refreshOnly && sourceView.current !== id)) return;
    sourceView.current = id;
    url.searchParams.set("source", id);
    if (revision === undefined) url.searchParams.delete("revision");
    else url.searchParams.set("revision", String(revision));
    if (offset === undefined) url.searchParams.delete("offset");
    else url.searchParams.set("offset", String(offset));
    window.history.replaceState(window.history.state, "", url);
    if (selection?.id !== snapshot.id || selection.revision.number !== snapshot.revision.number) {
      setPreview(1);
      setHighlight(undefined);
      setEvidenceSnapshot(undefined);
      setReviewContext(undefined);
      setFullText(false);
      url.searchParams.delete("quotation");
      url.searchParams.delete("source-view");
      window.history.replaceState(window.history.state, "", url);
      setReviewView("facts");
      setProposalId(undefined);
    }
    setSelection(snapshot);
    setItems((previous) => previous && {
      ...previous,
      items: previous.items.map((item) => item.id === snapshot.id ? { ...item, label: snapshot.label, label_key: snapshot.label_key } : item),
    });
    return snapshot;
  }

  useEffect(() => {
    if (evidenceTarget && (evidenceTarget.proposal === proposalId || allowSelection())) void view(evidenceTarget.id, evidenceTarget.revision).then(
      () => {
        if (evidenceTarget.proposal) reviewQuotation(evidenceTarget.proposal, false);
        if (!evidenceTarget.facts) selectReviewView("evidence");
        if (evidenceTarget.processing && processingTools.current) {
          processingTools.current.open = true;
          requestAnimationFrame(() => processingTools.current?.querySelector("summary")?.focus());
        }
      }, (failure: Error) => setError(failure.message),
    );
    // Only explicit requests should replace the selected source.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evidenceTarget]);

  useEffect(() => setReviewed([]), [reviewOffers]);

  const offers = (reviewOffers ?? []).filter((item) => item.status === "pending" || item.status === "reviewed");
  const confirmedCopies = (reviewOffers ?? []).filter((item) => item.status === "duplicate");
  const declaredCopies = (selection?.extraction?.duplicate_references ?? []).filter((copy) =>
    copy.resolved && !copy.proposal_id && !confirmedCopies.some((offer) =>
      offer.source_id === selection?.id && offer.label.toLowerCase() === copy.label.toLowerCase()));
  const isReviewed = (item: ReviewOffer) => item.status === "reviewed" || reviewed.includes(item.id) || batchSaved.includes(`${item.id}:${item.revision}`);
  const activeOffer = offers.find((item) => item.id === proposalId);
  const remaining = offers.filter((item) => !isReviewed(item));
  const ready = remaining.filter((item) => !item.needs_manual_entry);
  const intakeOffers = [...offers].sort((left, right) => Number(!!left.needs_manual_entry) - Number(!!right.needs_manual_entry));
  const nextOffer = remaining.find((item) => item.id !== proposalId);
  const completed = offers.length - remaining.length;
  const eligibleForBatch = remaining.filter((item) => !item.needs_manual_entry && !item.has_findings && item.facts?.length &&
    item.facts.every((fact) => (fact.status === "KNOWN" || (fact.status === "UNKNOWN" &&
      ["NOT_PROVIDED", "EXPLICIT_UNKNOWN"].includes(fact.missing_kind ?? ""))) &&
      fields.some((field) => field.key === fact.field)));
  const bulk = eligibleForBatch.filter((item) => !item.duplicate_target_id
    || eligibleForBatch.some((offer) => offer.id === item.duplicate_target_id && !offer.duplicate_target_id)
    || offers.some((offer) => offer.id === item.duplicate_target_id && isReviewed(offer)))
    .sort((left, right) => Number(Boolean(left.duplicate_of)) - Number(Boolean(right.duplicate_of)));
  const summaryFields = fields.filter((field) => offers.some((offer) => offer.facts?.some((fact) => fact.field === field.key)));

  function confirmSummary() {
    if (dirty.current || !bulk.length) return;
    setBatchNotice("");
    void run(async () => {
      let confirmedCount = 0;
      try {
        for (const offer of bulk) {
          const path = `/api/proposals/${offer.id}`;
          const proposal = await api<{ revision: number; run_state: string; stale: boolean;
            definition: { evidence?: { id: string }[] }; acknowledgements: string[] }>(path);
          if (proposal.revision !== offer.revision || proposal.stale || proposal.acknowledgements.length) {
            throw new Error(t("A quotation changed. Review its current values before confirming."));
          }
          if (proposal.run_state === "WAITING_REVIEW") {
            const request = write(csrf, "POST", {
              reviewed_evidence_ids: (proposal.definition.evidence ?? []).map((item) => item.id),
              acknowledged_findings: [],
            }, offer.revision);
            const identity = `${offer.id}:${offer.revision}`;
            const key = batchKeys.current.get(identity) ?? crypto.randomUUID();
            batchKeys.current.set(identity, key);
            request.headers.set("Idempotency-Key", key);
            await api(`${path}/confirm`, request);
          } else if (proposal.run_state !== "SUCCEEDED") {
            throw new Error(t("A quotation changed. Review its current values before confirming."));
          }
          setBatchSaved((saved) => [...saved, `${offer.id}:${offer.revision}`]);
          confirmedCount++;
        }
      } finally {
        onChanged();
        if (confirmedCount) setBatchNotice(t("{count} quotation reviews saved.", { count: confirmedCount }));
      }
      if (canCompare && bulk.length === remaining.length) {
        const unavailable = reviewOffers?.some((offer) => offer.status === "stale" || offer.status === "unavailable");
        onCompare(true, !unavailable);
      }
    }, "Saving quotation reviews…");
  }

  useEffect(() => {
    if (stage !== "review" || reviewView === "evidence" || proposalId || !offers.length || busy) return;
    const params = new URLSearchParams(window.location.search);
    const item = offers.find((offer) => offer.id === params.get("quotation"))
      ?? remaining.find((offer) => offer.source_id === (selection?.id ?? params.get("source")))
      ?? remaining[0] ?? offers[0];
    chooseOffer(item, false);
    // Selection is derived only when no quotation has been chosen.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, reviewView, proposalId, reviewOffers, busy]);

  function trackEdits(value: boolean) {
    dirty.current = value;
    onDirty(value);
  }

  function allowSelection() {
    if (!dirty.current) return true;
    if (!window.confirm(t("Discard unsaved quotation changes?"))) return false;
    trackEdits(false);
    return true;
  }

  function chooseOffer(offer: ReviewOffer, focus = true, viewMode: "facts" | "evidence" | "correct" = "facts", evidence?: ReviewEvidence) {
    if (!allowSelection()) return;
    void run(async () => {
      if (selection?.id !== offer.source_id || selection.revision.number !== offer.source_revision) {
        await view(offer.source_id, offer.source_revision);
      }
      reviewQuotation(offer.id, focus);
      if (viewMode === "evidence") {
        if (evidence) await showEvidence(evidence, offer.source_id, offer.source_revision);
        selectReviewView("evidence");
        requestAnimationFrame(() => document.getElementById("quote-evidence-title")?.focus());
      }
      if (viewMode === "correct") setCorrection({ id: offer.id, sequence: ++correctionSequence.current });
    }, viewMode === "evidence" ? "Opening original…" : "Opening quotation…");
  }

  function saveReview(id: string) {
    const previouslyReviewed = offers.some((offer) => offer.id === id && isReviewed(offer));
    setReviewed((current) => current.includes(id) ? current : [...current, id]);
    const index = offers.findIndex((offer) => offer.id === id);
    const following = [...offers.slice(index + 1), ...offers.slice(0, index)]
      .find((offer) => !isReviewed(offer));
    setReviewNotice("Data review saved.");
    onChanged();
    if (previouslyReviewed) return;
    if (following) chooseOffer(following);
    else if (canCompare) onCompare(true, true);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const target = event.currentTarget;
    const form = new FormData(target);
    setSavingSource(true);
    void run(async () => {
      const label = String(form.get("label") ?? "").trim() || undefined;
      if (mode === "upload") {
        const receipt = await api<Receipt>(`${root}/upload?language=${locale}`, {
          method: "POST", body: form,
          headers: { "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() },
        });
        if (receipt.resource_id) await viewSubmitted(receipt.resource_id);
        setItems(await api<SourcePage>(root));
        onChanged();
        target.reset();
        return;
      }
      const body = mode === "text"
        ? { input_kind: "MANUAL_TEXT", text: form.get("source_text"), language: locale }
        : { label, fields: captureFields(form, fields, locale), note: form.get("note") };
      const request = write(csrf, "POST", body);
      if (mode === "text") {
        const input = request.body;
        const key = textAttempt.current?.input === input ? textAttempt.current.key : crypto.randomUUID();
        textAttempt.current = { input, key };
        request.headers.set("Idempotency-Key", key);
      }
      const receipt = await api<Receipt>(`${root}/${mode}`, request);
      const id = receipt.resource_id ?? receipt.source_id;
      if (id) await viewSubmitted(id);
      setItems(await api<SourcePage>(root));
      onChanged();
      target.reset();
      if (mode === "text") textAttempt.current = undefined;
    }).finally(() => setSavingSource(false));
  }

  async function viewSubmitted(id: string) {
    const snapshot = await view(id);
    if (snapshot?.runs[0] && ["QUEUED", "RUNNING", "WAITING_RETRY"].includes(snapshot.runs[0].state)) {
      setSubmitted((current) => [...current.filter((item) => item.id !== id), snapshot]);
    }
  }

  function refreshProcessing(source: View, settled = false) {
    void view(source.id, source.revision.number, source.text_offset, true).catch((failure: Error) => setError(failure.message));
    if (settled) {
      setSubmitted((current) => current.filter((item) => item.id !== source.id));
      onChanged();
    }
  }

  function correct(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selection) return;
    const target = event.currentTarget;
    const form = new FormData(target);
    void run(async () => {
      await api<Receipt>(`${root}/${selection.id}/revisions`, write(csrf, "POST", {
        input_kind: "MANUAL_TEXT", text: form.get("corrected_text"), reason: form.get("reason"), language: locale,
      }, selection.current_revision));
      await view(selection.id);
      target.reset();
    });
  }

  function quoteList() {
    return <>
      {items?.items.length === 0 && <p>{t("Add a quotation to review its details and evidence.")}</p>}
      {items?.items.length ? <ul className="source-list quote-picker">{items.items.map((item) => <li key={item.id}>
        <button type="button" disabled={busy} aria-current={selection?.id === item.id || undefined}
          onClick={() => {
            if (selection?.id !== item.id && !allowSelection()) return;
            void run(async () => {
              await view(item.id);
              if (stage === "add") requestAnimationFrame(() => document.getElementById("pasted-result-heading")?.focus());
            });
          }}>
          <strong>{sourceLabel(locale, selection?.id === item.id ? selection : item)}</strong>
          <small>{t(item.kind === "MANUAL_TEXT" ? "Text source saved" : stage === "add"
            ? item.kind === "FILE" ? "Uploaded file" : "Manual entry"
            : confirmed.includes(item.id) ? "Reviewed" : "Awaiting review")}</small>
        </button>
      </li>)}</ul> : null}
      {items?.next_cursor && <button type="button" disabled={busy} onClick={() => void run(async () => {
        const next = await api<SourcePage>(`${root}?cursor=${items.next_cursor}`);
        setItems({ items: [...items.items, ...next.items], next_cursor: next.next_cursor });
      })}>{t("Load more sources")}</button>}
    </>;
  }

  function selectReviewView(next: "facts" | "evidence") {
    const url = new URL(window.location.href);
    url.searchParams.set("source-view", next);
    window.history.replaceState(window.history.state, "", url);
    setReviewView(next);
  }

  function reviewQuotation(id: string, focus = true) {
    if (id !== proposalId && !allowSelection()) return;
    setCorrection(undefined);
    setEvidenceSnapshot(undefined);
    setHighlight(undefined);
    setReviewContext(undefined);
    setFullText(false);
    const url = new URL(window.location.href);
    url.searchParams.set("quotation", id);
    url.searchParams.set("source-view", "facts");
    window.history.replaceState(window.history.state, "", url);
    setProposalId(id);
    setReviewView("facts");
    if (focus) {
      onReview();
      requestAnimationFrame(() => document.getElementById("quote-facts-title")?.focus());
    }
  }

  async function showEvidence(evidence: ReviewEvidence, source: string, revision: number) {
    const offset = Math.max(0, (evidence.start ?? 0) - 150);
    setEvidenceSnapshot(await api<View>(snapshotUrl(caseId, evidence.source_id ?? source, evidence.source_revision ?? revision, offset)));
    setHighlight(evidence);
    setFullText(false);
    if (evidence.page !== undefined) setPreview(evidence.page);
  }

  function reviewText(evidence?: TextEvidence | ReviewEvidence) {
    if (!selection) return;
    void run(async () => {
      if (evidence) {
        await showEvidence(evidence as ReviewEvidence, selection.id, selection.revision.number);
      } else {
        setFullText(true);
      }
      selectReviewView("evidence");
      if (stage !== "review") onReview();
      requestAnimationFrame(() => document.getElementById("quote-evidence-title")?.focus());
    });
  }

  const original = evidenceSnapshot ?? selection;
  const rangeStart = fullText ? undefined : highlight?.start ?? reviewContext?.start;
  const rangeEnd = fullText ? undefined : highlight?.end ?? reviewContext?.end;
  useEffect(() => {
    if (stage !== "review" || !selection || evidenceSnapshot || rangeStart === undefined) return;
    const position = Math.max(0, rangeStart - 150);
    const finish = rangeEnd ?? rangeStart;
    if (position >= selection.text_offset && finish <= selection.text_offset + Array.from(selection.text).length) return;
    const abort = new AbortController();
    void api<View>(snapshotUrl(caseId, selection.id, selection.revision.number, position), { signal: abort.signal })
      .then(setEvidenceSnapshot).catch(() => {});
    return () => abort.abort();
  }, [caseId, stage, selection, evidenceSnapshot, rangeStart, rangeEnd]);

  function fullOriginal(offset = 0) {
    if (!original) return;
    const source = original;
    void run(async () => {
      setEvidenceSnapshot(await api<View>(snapshotUrl(caseId, source.id, source.revision.number, offset)));
      setFullText(true);
    });
  }

  function pasteAction(mode: "retry" | "manual" | "rate", rateId?: string) {
    if (!selection) return;
    void run(async () => {
      const result = await api<{ id?: string; proposal_id?: string }>(
        `${root}/${selection.id}/paste-actions`, write(csrf, "POST", { mode, rate_id: rateId, ...(mode === "retry" ? { previous_run: selection.runs[0]?.id } : {}) }),
      );
      await view(selection.id, selection.revision.number, selection.text_offset);
      if (result.id && mode === "rate") onRate(result.id);
      if (result.proposal_id) reviewQuotation(result.proposal_id);
      onChanged();
    }, mode === "retry" ? "Restarting extraction…" : "Saving changes…");
  }

  function resultPanel(compact = false) {
    if (!selection || selection.kind !== "MANUAL_TEXT") return null;
    return <PastedResult key={selection.id} state={selection.runs[0]?.state} result={selection.extraction}
      offers={selection.proposals} fields={fields} archived={archived} canWrite={selection.current_revision === selection.revision.number}
      busy={busy} reviewOffer={reviewQuotation} viewEvidence={reviewText}
      action={pasteAction} currency={currency} selectedRate={rateId} compact={compact} />;
  }

  function originalText() {
    if (!original) return "";
    const chars = Array.from(original.text);
    const left = !fullText && rangeStart !== undefined ? Math.max(0, rangeStart - original.text_offset - 48) : 0;
    const right = !fullText && rangeEnd !== undefined
      ? Math.min(chars.length, Math.max(left, rangeEnd - original.text_offset + 48)) : chars.length;
    const start = (highlight?.start ?? (!fullText ? reviewContext?.start : undefined) ?? -1) - original.text_offset;
    const end = (highlight?.end ?? (!fullText ? reviewContext?.end : undefined) ?? -1) - original.text_offset;
    const before = left > 0 || original.text_offset > 0 ? "…" : "";
    const after = right < chars.length || original.next_offset !== null ? "…" : "";
    if (start < left || end > right || end <= start) return before + chars.slice(left, right).join("") + after;
    return <>{before}{chars.slice(left, start).join("")}<mark>{chars.slice(start, end).join("")}</mark>{chars.slice(end, right).join("")}{after}</>;
  }

  const emptyQueue = loadingOffers ? <LoadingStatus label={t("Loading quotations…")} />
    : reviewOffers && <p>{t("No quotations are ready for review yet.")}</p>;

  function quoteOption(offer: ReviewOffer) {
    return `${quotationLabel(locale, offer.label, offer.label_style)} · ${t(isReviewed(offer) ? "Data reviewed" : "Needs data review")}`;
  }

  return <>
    <section className="source-workspace" hidden={stage !== "add"} aria-labelledby="add-title">
      <h2 id="add-title" tabIndex={-1}>{t("Add quotations")}</h2>
      {stage === "add" && ready.length > 0 && <section className="intake-ready" aria-labelledby="intake-ready-title">
        <div role="status">
          <h3 id="intake-ready-title">{t(ready.length === 1 ? "One quotation is ready to review." : "{count} quotations are ready to review.", { count: ready.length })}</h3>
          <p>{t("Check that the data matches the original.")}</p>
        </div>
        <div className="source-actions">
          <button type="button" className="accent-action" disabled={busy} onClick={() => chooseOffer(ready[0])}>
            {t(ready.length === 1 ? "Review 1 quotation" : "Review {count} quotations", { count: ready.length })}
          </button>
          {!archived && <button type="button" className="quiet-button" disabled={busy}
            onClick={() => entryForm.current?.querySelector<HTMLElement>("input:not([type=hidden]), textarea")?.focus()}>
            {t("Add more quotations")}
          </button>}
        </div>
      </section>}
      {stage === "add" && showCreated && items?.items.length === 0 && !selection && !savingSource &&
        <p role="status">{t("Comparison created. Now add your quotations.")}</p>}
      {setupSummary}
      <p className="stage-intro">{t("Upload a document, paste an offer, or enter the details you have.")}</p>
      {error && stage === "add" && <p role="alert">{t(error)}</p>}
      <div className="intake-grid">

      <div className="intake-entry">
      {!archived && <form ref={entryForm} className="source-form" aria-busy={busy} action={`${root}/${mode}`} method="post"
        encType={mode === "upload" ? "multipart/form-data" : undefined} onSubmit={submit}>
        <div className="quote-methods" role="group" aria-label={t("Quotation entry method")}>
          {([["upload", "Upload file"], ["text", "Paste text"], ["form", "Enter manually"]] as const).map(([key, label]) =>
            <button type="button" key={key} aria-pressed={mode === key} disabled={busy || (key === "form" && !fields.length)}
              onClick={() => setMode(key)}>{t(label)}</button>)}
        </div>
        {mode === "upload" && <p>{t("When AI is configured, it uses selected quotation text and page images for extraction.")}</p>}
        <fieldset className="quote-entry-fields" disabled={busy}>
        {mode === "form" && <label>{t("Quotation name (optional)")}
          <input name="label" maxLength={160} />
        </label>}
        {mode === "form" ? <>
          <Fields fields={fields} />
          <label htmlFor="source-note">{t("Source note")}</label>
          <textarea id="source-note" name="note" maxLength={4000} />
        </> : mode === "upload" ? <>
          <label htmlFor="source-file">{t("File (PDF, TXT, PNG or JPEG, up to 3 MiB)")}</label>
          <input id="source-file" name="file" type="file" accept=".pdf,.txt,.png,.jpg,.jpeg" required />
        </> : <>
          <label htmlFor="source-text">{t("Paste one or more quotations")}</label>
          <p id="paste-helper">{t("Paste an email or text with several offers. We will separate the quotations and keep the original.")}</p>
          <textarea id="source-text" name="source_text" rows={5} required aria-describedby="paste-helper" />
        </>}
        <button className={ready.length ? "quiet-button" : undefined} disabled={busy}>
          {t(mode === "text" ? "Add quotations" : "Add quotation")}
        </button>
        </fieldset>
      </form>}
      {savingSource && <LoadingStatus label={t(mode === "upload" ? "Uploading quotation file…"
        : mode === "form" ? "Saving quotation…" : "Saving the quotation source…")} />}
      {pendingAction && <LoadingStatus label={t(pendingAction)} />}
      {submitted.some((source) => source.id !== selection?.id) &&
        <LoadingStatus label={t("Processing another quotation source…")} />}

      {stage === "add" && selection && <section className="intake-processing" aria-labelledby="pasted-result-heading">
        <h3 id="pasted-result-heading" tabIndex={-1}>{sourceLabel(locale, selection)}</h3>
        {resultPanel()}
        {selection.runs[0] && <Timeline key={selection.runs[0].id} id={selection.runs[0].id}
          initial={selection.runs[0].state} csrf={csrf} compact={selection.kind === "MANUAL_TEXT"}
          onDocumentRead={() => refreshProcessing(selection)} onSettled={() => refreshProcessing(selection, true)} />}
        {selection.kind !== "FORM" && selection.text && <details key={`original-${selection.id}`}>
          <summary>{t("View original text")}</summary>
          <pre className="source-text">{selection.text}</pre>
          {(selection.text_offset > 0 || selection.next_offset !== null) && <div className="source-actions">
            {selection.text_offset > 0 && <button type="button" onClick={() => void run(async () => {
              await view(selection.id, selection.revision.number, 0);
            })}>{t("Back to beginning")}</button>}
            {selection.next_offset !== null && <button type="button" onClick={() => void run(async () => {
              await view(selection.id, selection.revision.number, selection.next_offset ?? 0);
            })}>{t("Next page of text")}</button>}
          </div>}
        </details>}
        </section>}
      </div>
      <aside className="task-sheet quote-queue" aria-labelledby="quote-queue-title">
        <h3 id="quote-queue-title">{t("Quotations")}</h3>
        {stage === "add" && (offers.length || confirmedCopies.length || declaredCopies.length ? <ul className="source-list quote-picker">
          {intakeOffers.map((offer) => <li key={offer.id}>
            <button type="button" disabled={busy} onClick={() => chooseOffer(offer)}
              aria-label={offer.duplicate_of ? `${quotationLabel(locale, offer.label, offer.label_style)} · ${t("Duplicate of {quotation}", { quotation: offer.duplicate_of })}`
                : quotationLabel(locale, offer.label, offer.label_style)} aria-describedby={`intake-quote-${offer.id}`}>
              <strong>{quotationLabel(locale, offer.label, offer.label_style)}</strong>
              <small id={`intake-quote-${offer.id}`}>{offer.duplicate_of ? t("Duplicate of {quotation}", { quotation: offer.duplicate_of })
                : t(isReviewed(offer) ? "Data reviewed"
                : offer.needs_manual_entry ? "Details need manual entry" : "Needs data review")}</small>
            </button>
          </li>)}
          {confirmedCopies.map((offer) => <li key={offer.id}>
            <button type="button" disabled={busy} onClick={() => chooseOffer(offer, true, "evidence")}>
              <strong>{quotationLabel(locale, offer.label, offer.label_style)}</strong>
              <small>{offer.duplicate_of ? t("Duplicate of {quotation}", { quotation: offer.duplicate_of })
                : t("Confirmed duplicate · excluded")}</small>
            </button>
          </li>)}
          {declaredCopies.map((copy) => <li key={copy.evidence.id}>
            <button type="button" disabled={busy} onClick={() => reviewText(copy.evidence)}>
              <strong>{t("Quotation {label}", { label: copy.label })}</strong>
              <small>{t("Duplicate of quotation {quotation}", { quotation: copy.target })}</small>
            </button>
          </li>)}
        </ul> : emptyQueue)}
        {stage === "add" && Boolean(items?.items.length) && <details className="intake-sources">
          <summary>{t("Saved sources")}</summary>
          {quoteList()}
        </details>}
      </aside>
      </div>
    </section>
    {submitted.filter((source) => stage !== "add" || source.id !== selection?.id).map((source) =>
      <div hidden key={source.runs[0].id}>
        <Timeline id={source.runs[0].id} initial={source.runs[0].state} csrf={csrf} readOnly
          onSettled={() => refreshProcessing(source, true)} />
      </div>)}
    <section className="source-workspace" hidden={stage !== "review"} aria-labelledby="review-title">
      <h2 id="review-title">{t("Check the quotation data")}</h2>
      <p className="stage-intro">{t("Match the data to the original. Correct any mistakes and continue to the next quotation.")}</p>
      {error && stage === "review" && <p role="alert">{t(error)}</p>}
      {stage === "review" && pendingAction && pendingAction !== "Saving quotation reviews…" &&
        <LoadingStatus label={t(pendingAction)} />}
      {stage === "review" && <p className="visually-hidden" role="status">{t(reviewNotice)}</p>}
      {stage === "review" && <IngestionNotice issues={ingestionIssues} onOpen={onProcessing} />}
      {stage === "review" && (offers.length > 0 || confirmedCopies.length > 0 || declaredCopies.length > 0) && <section className="review-overview" aria-label={t("Quotation summary")}>
        <h3>{t("Quotation summary")}</h3>
        <ul className="review-overview-list">{offers.map((offer) => <li key={offer.id}>
          <div><strong>{quotationLabel(locale, offer.label, offer.label_style)}</strong>
            {offer.duplicate_of && <small>{t("Duplicate of {quotation}", { quotation: offer.duplicate_of })}</small>}
            <small>{t(isReviewed(offer) ? "Data reviewed" : bulk.includes(offer) ? "Included in this confirmation" : "Review individually")}</small>
          </div>
          <div className="review-overview-details">{!offer.duplicate_of && <><dl>{summaryFields.map((field) => {
            const fact = offer.facts?.find((item) => item.field === field.key);
            return <div key={field.key}><dt>{t(field.label)}</dt><dd>{fact?.status === "KNOWN" ? businessValue(fact.value, field, locale)
              : t(fact?.status === "CONFLICT" ? "Conflicting readings"
                : ["NOT_PROVIDED", "EXPLICIT_UNKNOWN"].includes(fact?.missing_kind ?? "") ? "Not provided" : "Needs review")}</dd></div>;
          })}</dl>
            <QuotationDetails details={offer.additional_details}
              onEvidence={(evidence) => chooseOffer(offer, false, "evidence", evidence)} /></>}
          </div>
          <div className="source-actions">
            {!archived && !offer.duplicate_of && <button type="button" disabled={busy} onClick={() => chooseOffer(offer, true, "correct")}>{t("Correct")}</button>}
            <button type="button" disabled={busy} onClick={() => chooseOffer(offer, true, "evidence")}>{t("View original")}</button>
          </div>
        </li>)}
        {confirmedCopies.map((offer) => <li key={offer.id}>
          <div><strong>{quotationLabel(locale, offer.label, offer.label_style)}</strong>
            <small>{offer.duplicate_of ? t("Duplicate of {quotation}", { quotation: offer.duplicate_of }) : t("Confirmed duplicate · excluded")}</small></div>
          <button type="button" className="quiet-button" disabled={busy}
            onClick={() => chooseOffer(offer, true, "evidence")}>{t("View original")}</button>
        </li>)}
        {declaredCopies.map((copy) =>
          <li key={copy.evidence.id}><div><strong>{t("Quotation {label}", { label: copy.label })}</strong>
            <small>{t("Duplicate of quotation {quotation}", { quotation: copy.target })}</small></div>
            <q>{copy.evidence.excerpt}</q>
            <button type="button" className="quiet-button" disabled={busy} onClick={() => reviewText(copy.evidence)}>{t("View original")}</button>
          </li>)}</ul>
        {pendingAction === "Saving quotation reviews…" ? <LoadingStatus label={t(pendingAction)} />
          : batchNotice && <p role="status">{batchNotice}</p>}
        {!archived && bulk.length > 0 && <div className="review-batch">
          <p>{t("Check the quotations marked for confirmation against the original. Confirmation records the facts and does not accept an offer.")}</p>
          {bulk.length < remaining.length && <p>{t("Quotations marked for individual review stay pending.")}</p>}
          <button type="button" className="accent-action" disabled={busy || dirty.current} onClick={confirmSummary}>
            {t(canCompare && bulk.length === remaining.length ? "Confirm data and compare" : "Confirm displayed data")}
          </button>
        </div>}
        {canCompare && offers.length > 0 && !remaining.length && <div className="review-batch">
          <button type="button" className="accent-action" onClick={() => onCompare()}>{t("Go to comparison")}</button>
        </div>}
      </section>}
      {offers.length > 0 ? <div className="review-navigation">
        <p>{t("{count} of {total} quotation records reviewed", {
          count: completed + confirmedCopies.length, total: offers.length + confirmedCopies.length,
        })}</p>
        {(confirmedCopies.length > 0 || offers.some((offer) => offer.duplicate_of)) &&
          <small>{t("Review totals include duplicate records.")}</small>}
        <nav aria-label={t("Quotations to review")} className={offers.length > 5 ? "review-tabs review-tabs-overflow" : "review-tabs"}>
          {offers.slice(0, 5).map((offer) => <button key={offer.id} type="button" className="quiet-button"
            disabled={busy} aria-current={offer.id === proposalId ? "true" : undefined} onClick={() => chooseOffer(offer)}>
            <strong>{quotationLabel(locale, offer.label, offer.label_style)}</strong>
            <small>{t(isReviewed(offer) ? "Data reviewed" : "Needs data review")}</small>
          </button>)}
        </nav>
        <div className={offers.length > 5 ? "review-chooser review-chooser-visible" : "review-chooser"}>
          <label htmlFor="review-quotation-choice">{t("Select quotation")}</label>
          <select id="review-quotation-choice" value={proposalId ?? ""} onChange={(event) => {
            const offer = offers.find((item) => item.id === event.target.value);
            if (offer) chooseOffer(offer);
          }}>
            {!activeOffer && <option value="">{t("Select quotation")}</option>}
            {offers.map((offer) => <option key={offer.id} value={offer.id}>{quoteOption(offer)}</option>)}
          </select>
        </div>
      </div> : emptyQueue}
      {selection && <section className="quotation-review-workspace">
        {selection.extraction?.duplicate_references?.filter((copy) => !copy.proposal_id).map((copy) => <p className="review-copy-reference" key={copy.evidence.id}>
          {t(copy.resolved ? "{label} is identified in the source as a copy of {target}."
            : "{label} refers to {target}. The matching offer still needs clarification.", { label: copy.label, target: copy.target })}
          {" "}<button type="button" className="quiet-button" onClick={() => reviewText(copy.evidence)}>
            {t("View duplicate declaration")}
          </button>
        </p>)}
        <div className="review-switch" role="group" aria-label={t("Quotation review view")}>
          <button type="button" aria-pressed={reviewView === "facts"} aria-controls="quote-facts"
            onClick={() => selectReviewView("facts")}>{t("Facts")}</button>
          <button type="button" aria-pressed={reviewView === "evidence"} aria-controls="quote-evidence"
            onClick={() => selectReviewView("evidence")}>{t("Original")}</button>
        </div>
        <div className="quote-review-grid" data-review-view={reviewView}>
        <section className="facts-panel" id="quote-facts">
          <h3 id="quote-facts-title" tabIndex={-1}>
            {activeOffer ? quotationLabel(locale, activeOffer.label, activeOffer.label_style)
              : quotationLabel(locale, selection.proposals.find((offer) => offer.id === proposalId)?.label,
                selection.proposals.find((offer) => offer.id === proposalId)?.label_style)}
          </h3>
          {activeOffer && <p className="review-position">{t("{position} of {total}", {
            position: offers.indexOf(activeOffer) + 1, total: offers.length,
          })} · {t(isReviewed(activeOffer) ? "Data reviewed" : "Needs data review")}</p>}
          {proposalId ? <ProposalReview id={proposalId} key={proposalId} csrf={csrf}
            includedInBatch={Boolean(activeOffer && bulk.includes(activeOffer))}
            editRequest={correction?.id === proposalId ? correction.sequence : undefined}
            rules={rules} onEvidence={reviewText} onContext={(value) => {
              setReviewContext(value);
              if (value.page !== undefined) setPreview(value.page);
            }} onDirty={trackEdits} onChanged={onChanged} onReviewed={saveReview}
            onContinue={canCompare ? onCompare : onRequirements}
            finalAction={nextOffer ? undefined : canCompare ? "Save review and see comparison" : "Save review"}
          /> : <p>{t("Quotation facts will appear here when processing is ready for review.")}</p>}
          {!remaining.length && !canCompare && completed > 0 && <button type="button" onClick={onRequirements}>
            {t("Review requirements")}
          </button>}
        </section>
        <section className="evidence-panel" id="quote-evidence">
          <h3 id="quote-evidence-title" tabIndex={-1}>{t("Original evidence")}</h3>
          {original && <p className="review-position">{sourceLabel(locale, original)}</p>}
          {!original?.text && !original?.document?.pages.some((page) => page.preview_available) &&
            <p>{t(selection.kind === "FORM" ? "This quotation was entered manually." : "Evidence will appear here after processing.")}</p>}
        <div className="source-reading">
        {original?.text && <pre className="source-text">{originalText()}</pre>}
        {original?.document?.pages.some((item) => item.preview_available) && <div className="document-preview">
          <label htmlFor="source-page">{t("Document page")}</label>
          <select id="source-page" value={preview} onChange={(event) => setPreview(Number(event.target.value))}>
            {original.document.pages.filter((item) => item.preview_available).map((item) =>
              <option key={item.page} value={item.page}>{t("Page")} {item.page}</option>,
            )}
          </select>
          <img className="page-preview" alt={t("Page {page} of {quotation}", { page: preview, quotation: sourceLabel(locale, original) })}
            src={`/api/sources/${original.id}/pages/${preview}?case_id=${caseId}&revision=${original.revision.number}`} />
        </div>}
        </div>
        <div className="source-actions">
        {original?.text && !fullText && <button type="button" disabled={busy}
          onClick={() => fullOriginal()}>{t("View full text")}</button>}
        {fullText && original && original.next_offset !== null && <button type="button" disabled={busy}
          onClick={() => fullOriginal(original.next_offset ?? 0)}>{t("Next page of text")}</button>}
        {fullText && reviewContext && <button type="button" className="quiet-button" onClick={() => {
          setEvidenceSnapshot(undefined); setHighlight(undefined); setFullText(false);
        }}>{t("Back to quotation passage")}</button>}
        </div>
        <details>
          <summary>{t("Source details")}</summary>
        <p>{t(selection.revision.reason)}</p>
        <p>{selection.revision.scan_state === "NOT_APPLICABLE"
          ? t("Antivirus does not apply to manually entered content.")
          : t("Antivirus {state}", { state: t(selection.revision.scan_state.toLowerCase()) })}</p>
        </details>
        {!archived && selection.kind === "MANUAL_TEXT" &&
          selection.revision.number === selection.current_revision && selection.text_offset === 0 &&
          selection.next_offset === null &&
          <details><summary>{t("Edit source text")}</summary><form key={`${selection.id}:${selection.current_revision}`}
            action={`${root}/${selection.id}/revisions`} method="post" onSubmit={correct}>
            <label htmlFor="corrected-text">{t("Corrected text")}</label>
            <textarea id="corrected-text" name="corrected_text" rows={5} defaultValue={selection.text} required />
            <label htmlFor="source-reason">{t("Correction reason")}</label>
            <input id="source-reason" name="reason" required maxLength={1000} />
            <button disabled={busy}>{t("Save source revision")}</button>
          </form></details>}
        </section>
        </div>
      </section>}
      {stage === "review" && <details ref={processingTools} className="review-source-tools"><summary>{t("Sources and processing")}</summary>
        {quoteList()}
        {selection && <>
          {selection.revision.number !== selection.current_revision && <p>{t("Viewing an earlier saved revision.")}</p>}
          <button type="button" disabled={busy} onClick={() => void run(() => view(selection.id))}>{t("Refresh source")}</button>
          {resultPanel(true)}
          {selection.runs[0] && <details><summary>{t("Processing timeline")}</summary>
            <Timeline key={selection.runs[0].id} id={selection.runs[0].id} initial={selection.runs[0].state} csrf={csrf}
              onSettled={() => { void view(selection.id, selection.revision.number).then(onChanged).catch(() => {}); }} />
          </details>}
        </>}
        {duplicates(selection?.id)}
      </details>}
      <div className="secondary-tools">
        <Assistant key={caseId} caseId={caseId} csrf={csrf} sources={(items?.items ?? []).map((item) => ({ ...item, label: sourceLabel(locale, item) }))} archived={archived} />
      </div>
    </section>
  </>;
}
