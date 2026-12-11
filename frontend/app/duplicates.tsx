"use client";

import { quotationLabel } from "./quotation-label";
import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useState } from "react";
import { api, write } from "./client";

interface Quote {
  id: string;
  revision_id: string;
  source_id: string;
  label: string;
  label_style?: string;
  source_declared_copy?: boolean;
}

interface Relation {
  id?: string;
  quote_revision_id: string;
  canonical_quote_revision_id: string;
  decision?: "CONFIRM" | "REJECT";
  reason: string;
}

export function Duplicates({ caseId, csrf, caseVersion, archived, onChanged, quotesVersion, sourceId }: {
  sourceId?: string;
  caseId: string; csrf: string; caseVersion: number; quotesVersion: number; archived: boolean; onChanged: () => void;
}) {
  const { t, locale } = useLocale();
  const root = `/api/cases/${caseId}`;
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [relations, setRelations] = useState<Relation[]>([]);
  const [candidates, setCandidates] = useState<Relation[]>([]);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string>();
  const [canonical, setCanonical] = useState<string>();
  const [busy, setBusy] = useState(false);

  function store(offers: { items: Quote[] }, table: { decisions: Relation[]; candidates: Relation[] }) {
    setQuotes(offers.items);
    setRelations(table.decisions);
    setCandidates(table.candidates);
  }

  async function load() {
    return Promise.all([
      api<{ items: Quote[] }>(`${root}/quotes`),
      api<{ decisions: Relation[]; candidates: Relation[] }>(`${root}/duplicate-decisions`),
    ] as const);
  }

  useEffect(() => {
    let active = true;
    void load().then(
      ([offers, table]) => { if (active) store(offers, table); },
      (failure: Error) => { if (active) setError(failure.message); },
    );
    return () => { active = false; };
    // The case version also changes after a duplicate decision.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [root, caseVersion, quotesVersion]);

  const label = (id: string) => {
    const quote = quotes.find((item) => item.revision_id === id);
    return quote ? quotationLabel(locale, quote.label, quote.label_style) : t("Quotation revision");
  };

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const draft = Object.fromEntries(new FormData(form));
    setBusy(true);
    setError("");
    try {
      await api(`${root}/duplicate-decisions`, write(csrf, "POST", draft, caseVersion));
      const [offers, table] = await load();
      store(offers, table);
      form.reset();
      setSelected("");
      setCanonical("");
      onChanged();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Could not update the duplicate decision."));
    } finally {
      setBusy(false);
    }
  }

  async function decideCandidate(item: Relation, decision: "CONFIRM" | "REJECT") {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api(`${root}/duplicate-decisions`, write(csrf, "POST", {
        quote_revision_id: item.quote_revision_id, canonical_quote_revision_id: item.canonical_quote_revision_id,
        decision, reason: decision === "CONFIRM" ? "Owner confirmed the suggested quotation match."
          : "Owner kept the quotations separate after reviewing the suggested match.",
      }, caseVersion));
      const [offers, table] = await load();
      store(offers, table);
      onChanged();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Could not save the decision."));
    } finally {
      setBusy(false);
    }
  }

  const currentRevisions = new Set(quotes.filter((quote) => quote.source_id === sourceId).map((quote) => quote.revision_id));
  const independentQuotes = quotes.filter((quote) => !quote.source_declared_copy);
  const relevant = sourceId ? candidates.filter((item) => currentRevisions.has(item.quote_revision_id)
    || currentRevisions.has(item.canonical_quote_revision_id)) : candidates;
  return <>
    {relevant.map((item) => <section className="duplicate-candidate" key={item.quote_revision_id + item.canonical_quote_revision_id}>
      <h4>{t("Possible duplicate:")} {label(item.quote_revision_id)}</h4>
      <p>{item.reason} {t("Compare with")} {label(item.canonical_quote_revision_id)}.</p>
      {!archived && <div className="setup-actions">
        <button type="button" disabled={busy} onClick={() => void decideCandidate(item, "CONFIRM")}>{t("Mark as duplicate of")} {label(item.canonical_quote_revision_id)}</button>
        <button type="button" disabled={busy} onClick={() => void decideCandidate(item, "REJECT")}>{t("Keep as separate quotation")}</button>
      </div>}
    </section>)}
    {error && <p role="alert">{t(error)}</p>}
    <details onToggle={(event) => {
      if (event.currentTarget.open) void load().then(([offers, table]) => store(offers, table)).catch(() => {});
    }}>
      <summary>{t("Quotation duplicates")}</summary>
      {quotes.length < 2 && <p>{t("Confirm at least two quotations to compare them for duplication.")}</p>}
      {[...candidates, ...relations].map((item) => <p key={item.id ?? item.quote_revision_id + item.canonical_quote_revision_id}>
        {label(item.quote_revision_id)} / {label(item.canonical_quote_revision_id)} · {t(item.decision ?? "Candidate")} · {t(item.reason)}{" "}
        {!archived && independentQuotes.some((quote) => quote.revision_id === item.quote_revision_id) &&
          independentQuotes.some((quote) => quote.revision_id === item.canonical_quote_revision_id) &&
          <button type="button" onClick={() => {
          setSelected(item.quote_revision_id);
          setCanonical(item.canonical_quote_revision_id);
        }}>{t("Review relation")}</button>}
      </p>)}
      {!archived && independentQuotes.length > 1 && <form action={`${root}/duplicate-decisions`} method="post" onSubmit={save}>
        <label htmlFor="duplicate-quote">{t("Potential duplicate")}</label>
        <select id="duplicate-quote" name="quote_revision_id" required value={selected ?? ""}
          onChange={(event) => setSelected(event.target.value)}>
          <option value="">{t("Select quotation")}</option>
          {independentQuotes.map((quote) => <option key={quote.id} value={quote.revision_id}>{quotationLabel(locale, quote.label, quote.label_style)}</option>)}
        </select>
        <label htmlFor="canonical-quote">{t("Canonical quotation")}</label>
        <select id="canonical-quote" name="canonical_quote_revision_id" required value={canonical ?? ""}
          onChange={(event) => setCanonical(event.target.value)}>
          <option value="">{t("Select quotation")}</option>
          {independentQuotes.map((quote) => <option key={quote.id} value={quote.revision_id}>{quotationLabel(locale, quote.label, quote.label_style)}</option>)}
        </select>
        <label htmlFor="duplicate-decision">{t("Decision")}</label>
        <select id="duplicate-decision" name="decision">
          <option value="CONFIRM">{t("Confirm duplicate")}</option>
          <option value="REJECT">{t("Reject relation")}</option>
        </select>
        <label htmlFor="duplicate-reason">{t("Decision reason")}</label>
        <input id="duplicate-reason" name="reason" required maxLength={1000} />
        <button disabled={busy}>{t("Save duplicate decision")}</button>
      </form>}
    </details>
  </>;
}
