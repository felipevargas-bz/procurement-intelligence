"use client";

import { useLocale } from "./i18n";
import { translate, type Locale } from "./messages";

import { type FormEvent, useEffect, useEffectEvent, useRef, useState } from "react";
import { ApiError, api, write } from "./client";
import type { SourceField } from "./field-values";
import type { Preference, Rule } from "./requirements-editor";
import { Timeline } from "./timeline";
import { PrioritiesDialog } from "./priorities";
import { purchaseTitle, setupCapacity } from "./setup-number";

type Currency = "USD" | "EUR" | "COP";
type Rules = { fields: SourceField[]; rules: Rule[]; preferences: Preference[] };
type Review = { title: string; description: string; requirements: Rules };
type Suggestion = Review & { grounding: { rule_id: string; excerpt: string }[]; questions: string[]; unresolved_mandatory?: { question: string }[] };
type Draft = { id: string; purchase: string; currency: Currency; version: number; active_run: string | null;
  edits: Review | null; proposal: Suggestion | null; active_direct: boolean | null; active_language: Locale | null; case_id: string | null };
type Run = { state: string; error: { code: string; detail: string } | null; allowed_actions: string[] };
const active = new Set(["QUEUED", "RUNNING", "WAITING_RETRY"]);
const creationKey = "purchase-creation-id";
let pendingInput: { purchase: string; currency: Currency; language: Locale } | undefined;

export function forgetPurchaseSetup() {
  pendingInput = undefined;
}
const defaultFields: SourceField[] = [
  { key: "price", label: "Quotation price", type: "money", report_if_missing: true },
  { key: "delivery_days", label: "Delivery", type: "integer", unit: "days", report_if_missing: true },
  { key: "warranty_months", label: "Warranty", type: "integer", unit: "months", report_if_missing: true },
];
const exampleCapacity: SourceField = {
  key: "capacity", label: "Rated capacity", type: "rated_capacity", report_if_missing: true,
};
const operators = {
  rated_capacity_at_least: "At least",
  gte: "At least",
  lte: "At most",
  eq: "Exactly",
  exists: "Must be stated",
  in: "One of",
};
const ratings = ["COP", "PRP", "ESP", "LTP"];
const exampleDescription = "A generator with at least 1,200 kW COP. Compare price and delivery.";

export function purchaseExampleLanguage(purchase: string): Locale | undefined {
  if (purchase.trim() === exampleDescription) return "en";
  if (purchase.trim() === translate("es", exampleDescription)) return "es";
}

function blankReview(purchase: string): Review {
  const exampleLanguage = purchaseExampleLanguage(purchase);
  return {
    title: exampleLanguage ? translate(exampleLanguage, "Generator quotation comparison") : purchaseTitle(purchase),
    description: purchase,
    requirements: {
      fields: exampleLanguage ? [...defaultFields, exampleCapacity] : defaultFields,
      rules: exampleLanguage ? [{
        id: crypto.randomUUID(), field: "capacity", label: translate(exampleLanguage, "Minimum generator capacity"),
        mandatory: true, operator: "rated_capacity_at_least", unit: "kW", rating: "COP", value: "1200",
      }] : [],
      preferences: [],
    },
  };
}

type CapacityEntry = { text: string; locale: Locale };
class InvalidCapacity extends Error {
  constructor(readonly ruleId: string) {
    super("Enter a valid nonnegative capacity using your language’s number format.");
  }
}

function prepareReview(review: Review, locale: Locale, capacityEntries: Record<string, CapacityEntry>): Review {
  const rules = review.requirements.rules.map((rule) => {
    const field = review.requirements.fields.find((value) => value.key === rule.field);
    const format = (value: unknown) => {
      if (field?.type === "integer" && typeof value === "string") {
        if (!/^-?\d+$/.test(value) || !Number.isSafeInteger(Number(value))) throw new Error(translate(locale, "Enter a whole number for {field}.", { field: translate(locale, field.label) }));
        return Number(value);
      }
      return value;
    };
    if (rule.operator === "exists") {
      return { id: rule.id, field: rule.field, mandatory: rule.mandatory, label: rule.label };
    }
    if (rule.operator === "rated_capacity_at_least") {
      if (!rule.rating) throw new Error("Choose an operating rating for the capacity requirement.");
      const entry = capacityEntries[rule.id];
      const value = entry ? setupCapacity(entry.text, entry.locale) : String(rule.value ?? "");
      if (!value) throw new InvalidCapacity(rule.id);
      return { ...rule, value };
    }
    return { ...rule, value: Array.isArray(rule.value) ? rule.value.map(format) : format(rule.value) };
  });
  return { title: review.title, description: review.description, requirements: { ...review.requirements, rules: rules.map((rule) =>
    "operator" in rule ? rule : { ...rule, operator: "exists" }) } };
}

function operatorFor(field: SourceField) {
  if (field.type === "rated_capacity") return "rated_capacity_at_least";
  return ["integer", "decimal", "money"].includes(field.type) ? "lte" : "exists";
}

function SetupProgress({ message, showSpinner = true }: { message: string; showSpinner?: boolean }) {
  return <p className="setup-progress" role="status">
    {showSpinner && <span className="loading-spinner" aria-hidden="true" />}
    {message}
  </p>;
}

export function Setup({ csrf, onCreated }: { csrf: string; onCreated: (id: string) => Promise<void> }) {
  const { t, locale } = useLocale();
  const [draft, setDraft] = useState<Draft>();
  const [restorable, setRestorable] = useState<Draft>();
  const [purchase, setPurchase] = useState(pendingInput?.purchase ?? "");
  const [currency, setCurrency] = useState<Currency>(pendingInput?.currency ?? "USD");
  const [review, setReview] = useState<Review>();
  const [proposed, setProposed] = useState<Suggestion>();
  const [priorityDraft, setPriorityDraft] = useState<Review>();
  const [showPriorities, setShowPriorities] = useState(false);
  const [pendingPriorities, setPendingPriorities] = useState<Preference[]>();
  const [provider, setProvider] = useState<string>();
  const [checkingProvider, setCheckingProvider] = useState(true);
  const [operationId, setOperationId] = useState<string>();
  const [status, setStatus] = useState<Run>();
  const [checking, setChecking] = useState(true);
  const [tracking, setTracking] = useState(false);
  const [connectionIssue, setConnectionIssue] = useState(false);
  const [openingError, setOpeningError] = useState(false);
  const [retryWarning, setRetryWarning] = useState(false);
  const [editIntake, setEditIntake] = useState(true);
  const [busy, setBusy] = useState(false);
  const [startingAI, setStartingAI] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newField, setNewField] = useState("");
  const [fieldKind, setFieldKind] = useState("text");
  const [capacityEntries, setCapacityEntries] = useState<Record<string, CapacityEntry>>({});
  const [invalidCapacity, setInvalidCapacity] = useState<string>();
  const [replaceExample, setReplaceExample] = useState(false);
  const purchaseField = useRef<HTMLTextAreaElement>(null);
  const replaceButton = useRef<HTMLButtonElement>(null);
  const submitting = useRef(false);
  const attempts = useRef(new Map<string, string>());
  const canPrepare = provider === "Configured";
  const preparing = !connectionIssue && (startingAI || (tracking && !status));
  const failure = Boolean(status && !active.has(status.state) && status.state !== "SUCCEEDED");
  const failedCurrent = failure && draft?.purchase === purchase.trim() && draft.currency === currency;
  const uncertain = status?.error?.code === "PROVIDER_OUTCOME_UNKNOWN"
    || status?.error?.code === "PROVIDER_TEMPORARILY_UNAVAILABLE";
  const mounted = useRef(false);

  function remember(id: string) {
    sessionStorage.setItem(creationKey, id);
    setOperationId(id);
  }

  async function openComparison(id: string) {
    setOpeningError(false);
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await onCreated(id);
        sessionStorage.removeItem(creationKey);
        forgetPurchaseSetup();
        return;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return;
        if (error instanceof ApiError && error.status < 500) break;
      }
    }
    setOpeningError(true);
  }

  function useDraft(value: Draft) {
    setDraft(value);
    setRestorable(undefined);
    setPurchase(value.purchase);
    setCurrency(value.currency);
    setProposed(value.proposal ?? undefined);
  }

  const resume = useEffectEvent(() => {
    const id = sessionStorage.getItem(creationKey);
    if (id && !new URLSearchParams(location.search).has("case")) {
      setOperationId(id);
      setTracking(true);
    } else {
      setChecking(false);
      void api<{ draft: Draft | null }>("/api/setups").then(({ draft }) => {
        if (mounted.current && draft) setRestorable(draft);
      }).catch(() => {});
    }
  });

  const finish = useEffectEvent(openComparison);

  useEffect(() => {
    if (!tracking || !operationId) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const value = await api<Draft>(`/api/setups/${operationId}`);
        if (cancelled) return;
        useDraft(value);
        setChecking(false);
        setConnectionIssue(false);
        if (value.case_id) {
          setTracking(false);
          await finish(value.case_id);
          return;
        }
        const observed = value.active_run ? await api<Run>(`/api/runs/${value.active_run}`) : undefined;
        if (cancelled) return;
        if (observed && (active.has(observed.state) || observed.state === "SUCCEEDED" && value.active_direct && !value.proposal)) {
          timer = setTimeout(poll, 1400);
          return;
        }
        setStatus(observed);
        const ready = value.edits ?? (observed?.state === "SUCCEEDED" ? value.proposal : null);
        if (ready) {
          setReview(ready);
          setPriorityDraft(ready);
          setShowPriorities(true);
        }
        setTracking(false);
      } catch (error) {
        if (cancelled) return;
        setChecking(false);
        if (error instanceof ApiError && error.status === 404) {
          setTracking(false);
          if (pendingInput) setError("We could not confirm that preparation started. You can retry or continue manually.");
        } else if (!(error instanceof ApiError && error.status === 401)) {
          setConnectionIssue(true);
          timer = setTimeout(poll, 2500);
        }
      }
    }
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [operationId, tracking]);

  useEffect(() => {
    const controller = new AbortController();
    mounted.current = true;
    resume();
    void refreshProvider(controller.signal);
    return () => { mounted.current = false; controller.abort(); };
  }, []);

  useEffect(() => {
    if (replaceExample) replaceButton.current?.focus();
  }, [replaceExample]);

  async function refreshProvider(signal?: AbortSignal) {
    setCheckingProvider(true);
    try {
      const result = await api<{ provider: { state: string } }>("/api/system/status", { signal });
      if (!signal?.aborted) setProvider(result.provider.state);
    } catch {
      if (!signal?.aborted) setProvider(undefined);
    } finally {
      if (!signal?.aborted) setCheckingProvider(false);
    }
  }

  function applyExample() {
    const example = t(exampleDescription);
    setPurchase(example);
    pendingInput = { purchase: example, currency, language: locale };
    setReplaceExample(false);
    setNotice("Example applied. You can edit it.");
    purchaseField.current?.focus();
  }

  async function mutate<T>(path: string, method: "POST" | "PATCH", data: unknown, version?: number) {
    const identity = JSON.stringify([path, method, version, data]);
    const key = attempts.current.get(identity) ?? crypto.randomUUID();
    attempts.current.set(identity, key);
    const request = write(csrf, method, data, version);
    (request.headers as Headers).set("Idempotency-Key", key);
    return api<T>(path, request);
  }

  function go(action: () => Promise<void>, startsAI = false) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setStartingAI(startsAI);
    setError("");
    setNotice("");
    void action().catch((failure: unknown) => {
      if (failure instanceof ApiError && failure.status === 401) return;
      if (failure instanceof InvalidCapacity) {
        setInvalidCapacity(failure.ruleId);
        requestAnimationFrame(() => document.getElementById(`capacity-${failure.ruleId}`)?.focus());
      } else setError(failure instanceof Error ? failure.message : "Could not save. Your edits are still here.");
    }).finally(() => {
      submitting.current = false;
      setBusy(false);
      setStartingAI(false);
    });
  }

  async function save(edits?: Review) {
    const data = { purchase, currency, edits };
    const existing = draft;
    const result = await mutate<Draft>(existing ? `/api/setups/${existing.id}` : "/api/setups",
      existing ? "PATCH" : "POST", data, existing?.version);
    setPurchase((current) => current === data.purchase ? result.purchase : current);
    setDraft(result);
    setProposed(result.proposal ?? undefined);
    setRestorable(undefined);
    return result;
  }

  function restore(value: Draft) {
    remember(value.id);
    useDraft(value);
    setReplaceExample(false);
    setNotice("");
    setCapacityEntries({});
    setInvalidCapacity(undefined);
    setTracking(Boolean(value.active_run));
    if (value.edits && !value.active_run) {
      setReview(value.edits);
      setPriorityDraft(value.edits);
      setShowPriorities(true);
    }
  }

  async function lookup(id: string): Promise<Draft | undefined> {
    try {
      return await api<Draft>(`/api/setups/${id}`);
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 404) throw error;
    }
  }

  async function createWithAI(retry = false) {
    setStatus(undefined);
    setRetryWarning(false);
    setConnectionIssue(false);
    const details = { purchase: purchase.trim(), currency, language: locale };
    const matches = !draft || (draft.purchase === details.purchase && draft.currency === currency);
    const id = (matches ? operationId : undefined) ?? crypto.randomUUID();
    remember(id);
    if (operationId === id && pendingInput?.purchase.trim() === details.purchase && pendingInput.currency === currency) {
      details.language = pendingInput.language;
    }
    pendingInput = details;
    const current = operationId === id ? await lookup(id) : undefined;
    if (current?.case_id) {
      useDraft(current);
      await openComparison(current.case_id);
      return;
    }
    try {
      if (!current) {
        const request = write(csrf, "POST", { ...details, operation_id: id, confirm_priorities: true });
        request.headers.set("Idempotency-Key", id);
        await api<Draft>("/api/setups", request);
      } else {
        const previous = current.active_run && await api<Run>(`/api/runs/${current.active_run}`);
        if (previous && (active.has(previous.state) || previous.state === "SUCCEEDED" && current.active_direct)) {
          setTracking(true);
          return;
        }
        if (retry && current.active_direct && previous && previous.allowed_actions.includes("retry")) {
          await mutate(`/api/runs/${current.active_run}/retry`, "POST", {});
          attempts.current.delete(JSON.stringify([`/api/runs/${current.active_run}/retry`, "POST", undefined, {}]));
        } else if (!previous || retry || previous.state === "SUCCEEDED") {
          await mutate(`/api/setups/${id}/prepare`, "POST",
            { language: current.active_language ?? locale, direct: true, confirm_priorities: true, previous_run: current.active_run }, current.version);
        }
      }
      setTracking(true);
    } catch (error) {
      if (!(error instanceof ApiError) || error.status >= 500 || error.status === 409) {
        setConnectionIssue(true);
        setTracking(true);
      } else throw error;
    }
  }

  async function continueManually() {
    const current = operationId ? await lookup(operationId) : undefined;
    if (current?.case_id) {
      useDraft(current);
      await openComparison(current.case_id);
      return;
    }
    if (current?.active_run) {
      const run = await api<Run>(`/api/runs/${current.active_run}`);
      if (active.has(run.state) || run.state === "SUCCEEDED" && current.active_direct) {
        setStatus(undefined);
        setTracking(true);
        return;
      }
    }
    let saved = current && current.purchase === purchase.trim() && current.currency === currency ? current : undefined;
    if (!saved && !current && operationId) {
      const request = write(csrf, "POST", { purchase, currency, operation_id: operationId, language: locale, generate: false });
      saved = await api<Draft>("/api/setups", request);
      if (saved.active_run || saved.case_id) {
        setStatus(undefined);
        setTracking(true);
        return;
      }
    }
    if (!saved) saved = await save();
    remember(saved.id);
    useDraft(saved);
    setReview(saved.edits ?? saved.proposal ?? blankReview(saved.purchase));
    setPriorityDraft(undefined);
    setEditIntake(false);
  }

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const automatic = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") !== "manual";
    if (automatic && (!canPrepare || failedCurrent)) return;
    go(automatic ? () => createWithAI() : continueManually, automatic);
  }

  function preparePriorities(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (draft && review) go(async () => {
      setInvalidCapacity(undefined);
      const data = prepareReview(review, locale, capacityEntries);
      if (JSON.stringify(data) !== JSON.stringify(priorityDraft)) {
        await save(data);
        setPendingPriorities(undefined);
      }
      setPriorityDraft(data);
      setShowPriorities(true);
    });
  }

  function closePriorities(choices: Preference[]) {
    setPendingPriorities(choices);
    setShowPriorities(false);
    requestAnimationFrame(() => document.getElementById(editIntake ? "resume-priorities" : "prepare-priorities")?.focus());
  }

  async function confirmPriorities(preferences: Preference[]) {
    if (!draft || !priorityDraft) return;
    const requirements = { ...priorityDraft.requirements, preferences };
    const updated = await mutate<{ id: string }>(`/api/setups/${draft.id}/confirm`, "POST",
      { title: priorityDraft.title, description: priorityDraft.description, requirements }, draft.version);
    setShowPriorities(false);
    setDraft({ ...draft, case_id: updated.id });
    await openComparison(updated.id);
  }

  function adjust(change: Partial<Rules>) {
    setReview((current) => current && ({ ...current, requirements: { ...current.requirements, ...change } }));
  }
  const rules = review?.requirements.rules ?? [];
  const fields = review?.requirements.fields ?? [];
  const preferences = review?.requirements.preferences ?? [];

  function changedRule(id: string, values: Partial<Rule>) {
    adjust({ rules: rules.map((rule) => rule.id === id ? { ...rule, ...values } : rule) });
  }

  return <section id="new-comparison" className="case-content new-case purchase-setup" aria-label={t("New comparison")}>
    {restorable && !draft && <p><button type="button" onClick={() => restore(restorable)}>{t("Continue saved setup")}</button></p>}
    {error && <p role="alert">{t(error)}</p>}
    {openingError && draft?.case_id && <div className="setup-feedback" role="status">
      <p>{t("The comparison was saved. We could not open it.")}</p>
      <button type="button" onClick={() => go(() => openComparison(draft.case_id!))}>{t("Open saved comparison")}</button>
    </div>}
    {notice && <p role="status">{t(notice)}</p>}
    {draft?.case_id && !openingError && <SetupProgress message={t("Opening your saved comparison…")} />}
    {!draft?.case_id && (editIntake && priorityDraft ? <>
      <h2>{t("Purchase requirements prepared")}</h2>
      <p>{priorityDraft.title}</p>
      <div className="setup-actions">
        <button type="button" className="accent-action" id="resume-priorities" onClick={() => setShowPriorities(true)}>{t("Confirm priorities")}</button>
        <button type="button" className="quiet-button" onClick={() => {
          setReview(priorityDraft);
          setEditIntake(false);
        }}>{t("Review requirements")}</button>
      </div>
    </> : editIntake ? <>
      <h2>{t("What do you need to buy?")}</h2>
      <p>{t("Describe what quotes must meet. You can edit the requirements when you add quotations.")}</p>
      <form onSubmit={start}>
        <label className="new-case-description">{t("Describe your purchase")}
          <textarea ref={purchaseField} required rows={4} maxLength={3000} value={purchase} readOnly={busy || tracking || checking}
            aria-describedby="purchase-example-heading purchase-example-copy"
            onChange={(event) => { pendingInput = { purchase: event.target.value, currency, language: locale }; setPurchase(event.target.value); setReplaceExample(false); setNotice(""); setRetryWarning(false); }}
            placeholder={t("Describe what you need to buy")} />
        </label>
        <section className="purchase-example" aria-labelledby="purchase-example-heading">
          <h3 id="purchase-example-heading">{t("Example")}</h3>
          <p id="purchase-example-copy">{t(exampleDescription)}</p>
          {replaceExample ? <>
            <p>{t("Replace your description with this example?")}</p>
            <div className="setup-actions">
              <button type="button" ref={replaceButton} disabled={busy || tracking} onClick={applyExample}>{t("Replace description")}</button>
              <button type="button" onClick={() => { setReplaceExample(false); purchaseField.current?.focus(); }}>{t("Keep my description")}</button>
            </div>
          </> : <button type="button" disabled={busy || tracking || checking} onClick={() => {
            if (purchase.trim() && purchase !== t(exampleDescription)) setReplaceExample(true);
            else applyExample();
          }}>{t("Use this example")}</button>}
        </section>
        <label>{t("Compare prices in")}
          <select value={currency} disabled={busy || tracking || checking} onChange={(event) => {
            const next = event.target.value as Currency;
            pendingInput = { purchase, currency: next, language: locale };
            setCurrency(next);
          }}>
            <option>USD</option><option>EUR</option><option>COP</option>
          </select>
        </label>
        {!failedCurrent && <div className="setup-actions">
          {canPrepare && <button type="submit" value="automatic" disabled={busy || tracking || checking}
            className={preparing ? "setup-action-running" : undefined}>
            {preparing && <span className="loading-spinner" aria-hidden="true" />}
            {t("Prepare requirements with AI")}
          </button>}
          <button type="submit" value="manual" className={canPrepare ? "quiet-button" : undefined}
            disabled={busy || tracking || checking}>{t("Enter requirements manually")}</button>
        </div>}
        {preparing && <SetupProgress message={t("Preparing your purchase requirements…")} showSpinner={!canPrepare} />}
        {connectionIssue && <SetupProgress message={t("Connection interrupted. Checking the saved creation status…")} />}
        {failedCurrent && <div className="setup-feedback">
          <div role="alert"><strong>{t("We could not prepare your requirements.")}</strong>
            <p>{t(status?.error?.detail ?? "Preparation ended before the comparison was created.")}</p>
          </div>
          {retryWarning && <p>{t("Retrying may incur another charge.")}</p>}
          <div className="setup-actions">
            <button type="button" disabled={busy || tracking || !canPrepare} onClick={() => {
              if (uncertain && !retryWarning) setRetryWarning(true);
              else go(() => createWithAI(true), true);
            }}>{t(retryWarning ? "Retry with the provider" : "Retry preparation")}</button>
            <button className="quiet-button" type="submit" value="manual" disabled={busy || tracking}>
              {t("Continue manually")}
            </button>
          </div>
        </div>}
      </form>
      {canPrepare ? <p>{t("Preparing with AI sends the description to the configured provider.")}</p> : <>
        <p role="status">{t(checkingProvider ? "Checking AI assistance…" : provider === "Free tier not confirmed"
          ? "AI is paused pending Free-tier confirmation. You can enter requirements manually."
          : provider === "Not configured" ? "AI assistance is unavailable. You can enter requirements manually."
          : "Could not check AI assistance. You can enter requirements manually.")}</p>
        {!checkingProvider && <button type="button" onClick={() => void refreshProvider()}>{t("Check AI status again")}</button>}
      </>}
    </> : review && <>
      <h2>{t("Review your comparison setup")}</h2>
      <form className="setup-review" onSubmit={preparePriorities}>
        <label>{t("Comparison title")}<input required maxLength={160} value={review.title}
          onChange={(event) => setReview({ ...review, title: event.target.value })} /></label>
        <label>{t("What you need")}<textarea rows={3} maxLength={4000} value={review.description}
          onChange={(event) => setReview({ ...review, description: event.target.value })} /></label>
        {proposed?.unresolved_mandatory?.map(({ question }) => <p className="setup-question" key={question}>{question}</p>)}
        {proposed?.questions.map((question) => <p className="setup-question" key={question}>{question}</p>)}
        <h3>{t("Required conditions")}</h3>
        {!rules.length && <p>{t("No required conditions have been added.")}</p>}
        {rules.map((rule) => {
          const field = fields.find((item) => item.key === rule.field);
          const origin = proposed?.grounding.find((entry) => entry.rule_id === rule.id);
          const amount = rule.value && typeof rule.value === "object" && !Array.isArray(rule.value)
            ? rule.value as Record<string, string> : undefined;
          return <fieldset key={rule.id}>
            <legend>{t(field?.label ?? "Condition")}</legend>
            <label>{t("Condition wording")}<input required maxLength={200} value={rule.label}
              onChange={(event) => changedRule(rule.id, { label: event.target.value })} /></label>
            <label className="check-label"><input type="checkbox" checked={rule.mandatory}
              onChange={(event) => changedRule(rule.id, { mandatory: event.target.checked })} /> {t("Must be met")}</label>
            {rule.operator === "rated_capacity_at_least" ? <div className="source-inputs">
              <label>{t("Minimum capacity")}<input id={`capacity-${rule.id}`} required inputMode="decimal"
                aria-invalid={invalidCapacity === rule.id || undefined}
                aria-describedby={invalidCapacity === rule.id ? `capacity-error-${rule.id}` : undefined}
                value={capacityEntries[rule.id]?.text ?? String(rule.value ?? "").replace(".", locale === "es" ? "," : ".")}
                onChange={(event) => {
                  const text = event.target.value;
                  setCapacityEntries((entries) => ({ ...entries, [rule.id]: { text, locale } }));
                  if (invalidCapacity === rule.id) setInvalidCapacity(undefined);
                }} />
                {invalidCapacity === rule.id && <small className="field-error" role="alert" id={`capacity-error-${rule.id}`}>
                  {t("Enter a valid nonnegative capacity using your language’s number format.")}
                </small>}
              </label>
              <label>{t("Capacity unit")}<select value={rule.unit ?? "kW"} onChange={(event) => changedRule(rule.id, { unit: event.target.value })}>
                <option>kW</option><option>kVA</option></select></label>
              <label>{t("Operating rating")}<select required value={rule.rating ?? ""} onChange={(event) => changedRule(rule.id, { rating: event.target.value })}>
                <option value="">{t("Select rating")}</option>{ratings.map((rating) => <option key={rating}>{rating}</option>)}
              </select></label>
            </div> : rule.operator !== "exists" && <>
              {rule.operator !== "in" && <label>{t("Condition")}
                <select value={rule.operator} onChange={(event) => changedRule(rule.id, { operator: event.target.value })}>
                  {(["money", "integer", "decimal"].includes(field?.type ?? "") ? ["eq", "gte", "lte"] : ["eq"]).map((key) =>
                    <option key={key} value={key}>{t(operators[key as keyof typeof operators])}</option>)}
                </select>
              </label>}
              {Array.isArray(rule.value) ? <p>{t("Allowed values:")} {rule.value.map((value) => typeof value === "object" ? t("Typed selection") : String(value)).join(", ")}</p>
                : amount ? <>
                  <label>{t("Amount")}<input required inputMode="decimal" value={amount.amount}
                    onChange={(event) => changedRule(rule.id, { value: { ...amount, amount: event.target.value } })} /></label>
                  {amount.currency && <label>{t("Currency")}<select value={amount.currency}
                    onChange={(event) => changedRule(rule.id, { value: { ...amount, currency: event.target.value } })}>
                    <option>USD</option><option>EUR</option><option>COP</option></select></label>}
                </> : <label>{t("Required value")}<input required value={String(rule.value ?? "")}
                  onChange={(event) => changedRule(rule.id, { value: typeof rule.value === "boolean" ? event.target.value === "true" : event.target.value })} /></label>}
            </>}
            {origin && <p>{t("From your description:")} <q>{origin.excerpt}</q></p>}
            <button type="button" onClick={() => adjust({ rules: rules.filter((item) => item.id !== rule.id) })}>{t("Remove condition")}</button>
          </fieldset>;
        })}
        <label>{t("Add a condition for")}
          <select value="" onChange={(event) => {
            const field = fields.find((item) => item.key === event.target.value);
            if (!field) return;
            const operator = operatorFor(field);
            const value = field.type === "money" ? { amount: "", currency } : "";
            adjust({ rules: [...rules, { id: crypto.randomUUID(), field: field.key, label: field.label,
              mandatory: true, operator, ...(operator === "exists" ? {} : { value }),
              ...(operator === "rated_capacity_at_least" ? { unit: field.unit ?? "kW", rating: "" } : {}) }] });
          }}>
            <option value="">{t("Choose a detail")}</option>
            {fields.map((field) => <option key={field.key} value={field.key}>{t(field.label)}</option>)}
          </select>
        </label>
        <h3>{t("Details to collect")}</h3>
        {fields.map((field) => <div className="setup-field" key={field.key}>
          <span>{t(field.label)}{field.unit ? ` (${t(field.unit)})` : ""}</span>
          {fields.length > 1 && !rules.some((rule) => rule.field === field.key) &&
            <button type="button" aria-label={t("Remove {field}", { field: t(field.label) })} onClick={() => adjust({
              fields: fields.filter((item) => item.key !== field.key),
              preferences: preferences.filter((item) => item.field !== field.key &&
                !(field.type === "money" && item.field === "normalized_price" &&
                  (field.key === "price" || fields.filter((item) => item.type === "money").length === 1))),
            })}>{t("Remove")}</button>}
        </div>)}
        <div className="source-inputs">
          <label>{t("New detail")}<input maxLength={100} value={newField} onChange={(event) => setNewField(event.target.value)} /></label>
          <label>{t("What to collect")}<select value={fieldKind} onChange={(event) => setFieldKind(event.target.value)}>
            <option value="text">{t("Text")}</option><option value="integer">{t("Whole number")}</option>
            <option value="decimal">{t("Decimal")}</option><option value="money">{t("Price")}</option>
            <option value="rated_capacity">{t("Rated capacity")}</option>
          </select></label>
        </div>
        <button type="button" disabled={!newField.trim() || fields.length >= 64} onClick={() => {
          const stem = newField.trim().normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 42);
          let key = /^[a-z]/.test(stem) ? stem : `detail_${stem}`;
          if (key === "normalized_price" || fields.some((field) => field.key === key)) key += "_" + crypto.randomUUID().slice(0, 8);
          adjust({ fields: [...fields, { key, label: newField.trim(), type: fieldKind, report_if_missing: true }] });
          setNewField("");
        }}>{t("Add detail to collect")}</button>
        <div className="setup-actions">
          <button id="prepare-priorities" disabled={busy}>{t("Confirm priorities")}</button>
          <button type="button" disabled={busy} onClick={() => go(async () => {
            await save(prepareReview(review, locale, capacityEntries));
            setNotice("Setup draft saved.");
          })}>{t("Save draft")}</button>
          <button type="button" onClick={() => { setPriorityDraft(undefined); setPendingPriorities(undefined); setEditIntake(true); }}>{t("Edit description")}</button>
        </div>
      </form>
    </>)}
    {showPriorities && priorityDraft && !draft?.case_id && <PrioritiesDialog
      fields={priorityDraft.requirements.fields} rules={priorityDraft.requirements.rules}
      preferences={priorityDraft.requirements.preferences} currency={currency}
      pendingPreferences={pendingPriorities} onBack={closePriorities} onSave={confirmPriorities} />}
    {failedCurrent && draft?.active_run && <details className="setup-diagnostics">
      <summary>{t("Technical details")}</summary>
      <p>{t("Reference")} {draft.active_run}</p>
      <Timeline id={draft.active_run} initial={status?.state ?? "FAILED"} csrf={csrf} onSettled={() => {}} readOnly />
    </details>}
  </section>;
}
