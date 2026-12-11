"use client";

import { LoadingStatus } from "./loading-status";
import { type FormEvent, useEffect, useEffectEvent, useRef, useState } from "react";
import { useLocale } from "./i18n";
import { translate, type Locale } from "./messages";
import { api, write } from "./client";
import { businessValue } from "./business-value";
import { Fields, captureFields, type SourceField } from "./field-values";
import { Timeline } from "./timeline";
import { quotationLabel } from "./quotation-label";
import { QuotationDetails, type QuotationDetail } from "./quotation-details";
import type { Rule } from "./requirements-editor";

export interface ReviewEvidence {
  id: string; excerpt: string; kind: string; page?: number; start?: number; end?: number;
  source_id?: string; source_revision?: number;
}
export interface ReviewContext { start?: number; end?: number; page?: number }
interface Fact {
  field: string;
  status: "KNOWN" | "UNKNOWN" | "CONFLICT";
  value: unknown;
  reason: string | null;
  owner_assertion?: { reason: string; previous_evidence_refs?: string[] };
  evidence_refs: string[];
  missing_kind?: "NOT_PROVIDED" | "NOT_EXTRACTED" | "UNREADABLE" | "EXPLICIT_UNKNOWN" | "UNRESOLVED";
  alternatives?: { value: unknown; method: string; evidence_refs?: string[] }[];
}
interface Proposal {
  id: string;
  source_id: string;
  source_revision: number;
  revision: number;
  kind: "QUOTATION" | "REQUIREMENTS";
  run_state: string;
  stale: boolean;
  archived: boolean;
  rejected: boolean;
  acknowledgements: string[];
  fields: SourceField[];
  definition: {
    quotation_label?: string;
    label_style?: string;
    candidate_start?: number;
    candidate_end?: number;
    requirements?: { rules: Rule[] };
    facts?: Fact[];
    additional_details?: QuotationDetail[];
    source_duplicate?: { target_label: string; evidence: ReviewEvidence };
    evidence?: ReviewEvidence[];
    findings?: { code: string; detail: string; field?: string }[];
    coverage_complete: boolean;
  };
}

function signature(value: unknown) {
  if (value && typeof value === "object") {
    const record = Object.fromEntries(Object.entries(value).map(([key, part]) => [
      key, key === "amount" && typeof part === "string" ? decimalSignature(part) : part,
    ]).sort(([left], [right]) => left.localeCompare(right)));
    return JSON.stringify(record);
  }
  return JSON.stringify(value ?? null);
}

function decimalSignature(value: string) {
  return value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

function showFact(fact: Fact, field: SourceField | undefined, complete: boolean, locale: Locale) {
  if (fact.status === "CONFLICT") return translate(locale, "Conflicting sources");
  if (fact.missing_kind === "EXPLICIT_UNKNOWN" || fact.missing_kind === "NOT_PROVIDED") {
    return translate(locale, "Not stated in the quotation");
  }
  if (fact.missing_kind === "UNRESOLVED") return translate(locale, "Needs clarification");
  if (fact.missing_kind === "UNREADABLE") return translate(locale, "Unreadable");
  if (fact.missing_kind === "NOT_EXTRACTED" || (fact.status === "UNKNOWN" && !fact.owner_assertion && !complete)) {
    return translate(locale, "Not extracted");
  }
  return businessValue(fact.value, field, locale);
}

export function ProposalReview({
  id, csrf, onChanged, onReviewed, onEvidence, onContext, onDirty, onContinue, rules = [], finalAction, editRequest, includedInBatch,
}: {
  id: string; csrf: string; onChanged?: () => void; onReviewed?: (id: string) => void;
  onEvidence?: (value: ReviewEvidence) => void; onContext?: (value: ReviewContext) => void;
  onDirty?: (value: boolean) => void; onContinue?: () => void; rules?: Rule[]; finalAction?: string; editRequest?: number; includedInBatch?: boolean;
}) {
  const { t, locale } = useLocale();
  const path = `/api/proposals/${id}`;
  const [proposal, setProposal] = useState<Proposal>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState(false);
  const [edited, setEdited] = useState(false);
  const [note, setNote] = useState("");
  const [formVersion, resetForm] = useState(0);
  const [assisted, setAssisted] = useState<string>();
  const lock = useRef(false);
  const attempt = useRef<{ input: string; key: string } | undefined>(undefined);
  const contextChanged = useEffectEvent((item: Proposal) => {
    const pointers = (item.definition.evidence ?? []).filter((pointer) =>
      pointer.source_id === item.source_id && pointer.source_revision === item.source_revision);
    const ranges = pointers.filter((pointer) => pointer.start !== undefined && pointer.end !== undefined);
    const firstPage = pointers.find((pointer) => pointer.page !== undefined)?.page;
    onContext?.({
      start: item.definition.candidate_start ?? (ranges.length ? Math.min(...ranges.map((pointer) => pointer.start!)) : undefined),
      end: item.definition.candidate_end ?? (ranges.length ? Math.max(...ranges.map((pointer) => pointer.end!)) : undefined),
      page: firstPage,
    });
  });

  useEffect(() => {
    let active = true;
    api<Proposal>(path).then(
      (value) => { if (active) { setProposal(value); contextChanged(value); } },
      (failure: Error) => { if (active) setError(failure.message); },
    );
    return () => { active = false; };
  }, [path]);

  async function run(action: () => Promise<void>, status = "Saving review…") {
    if (lock.current) return;
    lock.current = true;
    setBusy(status);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Review action failed. Your edits are still here."));
    } finally {
      lock.current = false;
      setBusy("");
    }
  }

  const facts = proposal?.definition.facts ?? [];
  const evidence = proposal?.definition.evidence ?? [];
  const findings = proposal?.definition.findings ?? [];
  const fields = proposal?.fields ?? [];
  const originals = Object.fromEntries(facts.map((fact) => [fact.field, fact.value]));
  const reviewed = proposal?.run_state === "SUCCEEDED";
  const requirements = proposal?.kind === "REQUIREMENTS";
  const readonly = !proposal || proposal.stale || proposal.archived || proposal.rejected ||
    !["WAITING_REVIEW", "SUCCEEDED"].includes(proposal.run_state);

  function differences(values: FormData) {
    if (!editing) return {};
    return Object.fromEntries(Object.entries(captureFields(values, fields, locale, true)).filter(([key, value]) => {
      const original = originals[key];
      const decimal = fields.some((field) => field.key === key && field.type === "decimal");
      if (decimal && typeof value === "string" && typeof original === "string") {
        return decimalSignature(value) !== decimalSignature(original);
      }
      return signature(value) !== signature(original);
    }));
  }

  function noteChanges(event: FormEvent<HTMLFormElement>) {
    const values = new FormData(event.currentTarget);
    let dirty = Boolean(String(values.get("reason") ?? "").trim());
    try {
      const changed = Object.keys(differences(values)).length > 0;
      setEdited(changed);
      dirty ||= changed;
    } catch {
      setEdited(true);
      dirty = true;
    }
    onDirty?.(dirty);
  }

  function startEditing() {
    if (proposal?.definition.source_duplicate) return;
    setEditing(true);
    requestAnimationFrame(() => document.getElementById(`review-fields-${id}`)?.querySelector<HTMLElement>("input,select")?.focus());
  }

  const enterCorrection = useEffectEvent(startEditing);
  useEffect(() => {
    if (editRequest && !readonly) enterCorrection();
  }, [editRequest, readonly]);

  function cancel() {
    setEditing(false);
    setEdited(false);
    setNote("");
    setError("");
    setNotice("");
    resetForm((value) => value + 1);
    onDirty?.(false);
    requestAnimationFrame(() => document.getElementById(`edit-review-${id}`)?.focus());
  }

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!proposal || readonly) return;
    const values = new FormData(event.currentTarget);
    const reason = String(values.get("reason") ?? "").trim();
    void run(async () => {
      const changes = differences(values);
      const changed = Object.keys(changes).length > 0;
      if (changed && !reason) throw new Error("Enter one note explaining what you corrected.");
      if (editing && !changed) throw new Error("Change at least one value or cancel editing.");
      const request = write(csrf, "POST", {
        reviewed_evidence_ids: evidence.map((item) => item.id),
        acknowledged_findings: proposal.acknowledgements,
        ...(reason ? { reason } : {}),
        ...(changed ? { changes } : {}),
      }, proposal.revision);
      const input = `${proposal.revision}:${request.body}`;
      const key = attempt.current?.input === input ? attempt.current.key : crypto.randomUUID();
      attempt.current = { input, key };
      request.headers.set("Idempotency-Key", key);
      await api(`${path}/confirm`, request);
      onDirty?.(false);
      setEditing(false);
      setEdited(false);
      setNote("");
      setNotice("Data review saved.");
      resetForm((value) => value + 1);
      if (onReviewed) onReviewed(id);
      else onChanged?.();
      void api<Proposal>(path).then(setProposal).catch(() => {});
    });
  }

  function reject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!proposal) return;
    const form = new FormData(event.currentTarget);
    void run(async () => {
      const result = await api<Proposal>(`${path}/reject`, write(csrf, "POST", { reason: form.get("reason") }, proposal.revision));
      setProposal(result);
      setNotice("Extraction draft discarded.");
      onChanged?.();
    }, "Discarding extraction draft…");
  }

  function assist(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!proposal) return;
    const values = new FormData(event.currentTarget);
    void run(async () => {
      const response = await api<{ run_id: string }>(`${path}/revisions`, write(csrf, "POST", {
        mode: "ASSISTED", instruction: values.get("instruction"), language: locale,
      }, proposal.revision));
      setAssisted(response.run_id);
    }, "Requesting assisted revision…");
  }

  const action = requirements ? "Confirm requirements" : reviewed ? "Save changes"
    : finalAction ?? (editing ? "Save review and continue" : "Data correct, next");
  const optionalConfirmation = includedInBatch && !editing && !requirements;
  return <section className="proposal-review" aria-label={t("Proposal review")}>
    {!onReviewed && <h4>{quotationLabel(locale, proposal?.definition.quotation_label, proposal?.definition.label_style)}</h4>}
    {error && <p role="alert">{t(error)}</p>}
    {notice && <p role="status">{t(notice)}</p>}
    {!proposal && !error && <LoadingStatus label={t("Loading quotation details…")} />}
    {proposal && <>
      {proposal.stale && <p role="status">{t("The source or requirements changed. Review the latest draft before confirming.")}</p>}
      {proposal.rejected && <p role="status">{t("Extraction draft discarded.")}</p>}
      {proposal.definition.source_duplicate && <p>
        {t("Duplicate of {quotation}", { quotation: proposal.definition.source_duplicate.target_label })}
        {onEvidence && <button type="button" className="quiet-button" onClick={() => onEvidence(proposal.definition.source_duplicate!.evidence)}>
          {t("View duplicate declaration")}
        </button>}
      </p>}
      {requirements && <ul>{proposal.definition.requirements?.rules.map((rule) =>
        <li key={rule.id}>{t(rule.label)} · {t(rule.mandatory ? "Required" : "Optional")}</li>)}</ul>}
      {!editing && facts.length > 0 && <dl className="review-facts">{facts.map((fact) => {
        const field = fields.find((item) => item.key === fact.field);
        const name = t(field?.label ?? "Additional detail");
        const value = fact.value as { unit?: string; rating?: string } | null;
        const capacity = rules.find((rule) => rule.mandatory && rule.field === fact.field && rule.operator === "rated_capacity_at_least");
        const unmatched = capacity && (!value || value.unit !== capacity.unit || value.rating !== capacity.rating);
        const references = [...fact.evidence_refs, ...(fact.owner_assertion?.previous_evidence_refs ?? []),
          ...(fact.alternatives ?? []).flatMap((alternative) => alternative.evidence_refs ?? [])];
        const pointers = [...new Set(references)].flatMap((ref) => evidence.filter((item) => item.id === ref));
        return <div key={fact.field}>
          <dt>{name}</dt><dd>
            <span>{showFact(fact, field, proposal.definition.coverage_complete, locale)}</span>
            {fact.owner_assertion && <small>{t("Owner entered ·")} {fact.owner_assertion.reason}</small>}
            {unmatched && <small>{t("Clarify capacity in {unit} {rating} for comparison.", {
              unit: capacity.unit ?? "", rating: capacity.rating ?? "",
            })}</small>}
            {pointers.map((pointer, index) => onEvidence
              ? <button key={pointer.id} type="button" className="quiet-button review-evidence-link"
                  aria-label={t("View {field} in the original", { field: name }) + (pointers.length > 1 ? ` ${index + 1}` : "")}
                  onClick={() => onEvidence(pointer)}>{t("View in the original")}{pointers.length > 1 ? ` ${index + 1}` : ""}</button>
              : <small key={pointer.id}><q>{pointer.excerpt}</q></small>)}
          </dd>
        </div>;
      })}</dl>}
      {!editing && <QuotationDetails details={proposal.definition.additional_details} onEvidence={onEvidence} />}
      {findings.length > 0 && <div className="review-findings">
        <p>{t("Check these findings when you review the data.")}</p>
        <ul>{findings.map((finding, index) => <li key={index}>{t(finding.detail)}</li>)}</ul>
      </div>}
      {!readonly && (!reviewed || editing) && <form key={formVersion} action={`${path}/confirm`} method="post"
        onSubmit={apply} onChange={noteChanges} aria-busy={Boolean(busy)}>
        <fieldset id={`review-fields-${id}`} className="review-edit-fields" disabled={Boolean(busy)}>
          {editing && <Fields fields={fields} initial={originals} prefix={`correction-${id}`} localized />}
          {editing ? <label hidden={!edited}>{t("Why did you correct these data?")}
            <input name="reason" maxLength={1000} required={edited} value={note} onChange={(event) => setNote(event.target.value)} />
          </label> : requirements ? <label>{t("Confirmation note")}
            <input name="reason" maxLength={1000} required />
          </label> : null}
        </fieldset>
        {!optionalConfirmation && <p className="review-action-help">{t(requirements ? "Use these requirements for comparison."
          : "Review confirms the data. It does not accept the supplier’s offer.")}</p>}
        <div className="setup-actions">
          {busy === "Saving review…" && !optionalConfirmation && <LoadingStatus label={t(busy)} />}
          {!optionalConfirmation && <button disabled={Boolean(busy) || (editing && !edited)}>{t(action)}</button>}
          {editing ? <button type="button" className="quiet-button" disabled={Boolean(busy)} onClick={cancel}>{t("Cancel changes")}</button>
            : !requirements && !proposal.definition.source_duplicate && <button type="button" id={`edit-review-${id}`} className="quiet-button" onClick={startEditing}>{t("Correct data")}</button>}
        </div>
        {!editing && !requirements && <details className="optional-review-note">
          <summary>{t(optionalConfirmation ? "Confirm this quotation individually" : "Add a note")}</summary>
          <label>{t("Review note")}<input name="reason" maxLength={1000} value={note} disabled={Boolean(busy)}
            onChange={(event) => setNote(event.target.value)} /></label>
          {busy === "Saving review…" && optionalConfirmation && <LoadingStatus label={t(busy)} />}
          {optionalConfirmation && <button className="quiet-button" disabled={Boolean(busy)}>{t(action)}</button>}
        </details>}
      </form>}
      {reviewed && !editing && !requirements && <div className="setup-actions">
        {!readonly && !proposal.definition.source_duplicate && <button type="button" id={`edit-review-${id}`} onClick={startEditing}>{t("Correct data")}</button>}
        {onContinue && <button type="button" className="quiet-button" onClick={onContinue}>{t("Back to comparison")}</button>}
      </div>}
      {!readonly && !editing && !reviewed && <details><summary>{t("Other review actions")}</summary>
        <form action={`${path}/reject`} method="post" onSubmit={reject}>
          <p>{t("Discarding an extraction draft leaves the supplier’s offer and original source intact.")}</p>
          <label>{t("Reason to discard draft")}<input name="reason" maxLength={1000} required /></label>
          <button disabled={Boolean(busy)}>{t("Discard extraction draft")}</button>
        </form>
        {!requirements && <form action={`${path}/revisions`} method="post" onSubmit={assist}>
          <label>{t("Ask for an assisted revision")}<textarea name="instruction" maxLength={1000} required /></label>
          <p>{t("Selected source excerpts are sent to the configured provider.")}</p>
          <button disabled={Boolean(busy)}>{t("Request assisted revision")}</button>
        </form>}
      </details>}
      {busy && busy !== "Saving review…" && <LoadingStatus label={t(busy)} />}
      {assisted && <Timeline key={assisted} id={assisted} initial="QUEUED" csrf={csrf}
        onSettled={() => { void api<Proposal>(path).then((value) => { setProposal(value); onChanged?.(); }).catch(() => {}); }} />}
    </>}
  </section>;
}
