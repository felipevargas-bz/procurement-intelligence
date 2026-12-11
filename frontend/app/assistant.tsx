"use client";

import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useState } from "react";
import { api, write } from "./client";
import { ProposalReview } from "./proposal-review";
import { Timeline } from "./timeline";

interface Message {
  id: string;
  role: "OWNER" | "ASSISTANT";
  body: string;
  proposal_id: string | null;
  evidence: { id: string; excerpt: string }[];
}

export function Assistant({ caseId, csrf, sources, archived }: {
  caseId: string; csrf: string; sources: { id: string; label: string }[]; archived: boolean;
}) {
  const { t, locale } = useLocale();
  const path = `/api/cases/${caseId}/assistant`;
  const [messages, setMessages] = useState<Message[]>([]);
  const [error, setError] = useState("");
  const [run, setRun] = useState<string>();
  const [selected, setSelected] = useState<string>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let open = true;
    api<{ items: Message[] }>(path).then(
      (value) => { if (open) setMessages(value.items); },
      (failure: Error) => { if (open) setError(failure.message); },
    );
    return () => { open = false; };
  }, [path]);

  async function reload() {
    setMessages((await api<{ items: Message[] }>(path)).items);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const value = await api<{ run_id: string }>(path, write(csrf, "POST", {
        action: data.get("action"), message: data.get("message"), source_ids: data.getAll("source_ids"), language: locale,
      }));
      setRun(value.run_id);
      form.reset();
      await reload();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Assistant request failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details>
      <summary>{t("Assistant")}</summary>
      {error && <p role="alert">{t(error)}</p>}
      {messages.length > 0 && <ol>{messages.map((entry) => <li key={entry.id}>
        <strong>{t(entry.role === "OWNER" ? "Owner" : "Assistant")}</strong><p>{entry.body}</p>
        {entry.evidence.map((item) => <p key={item.id}><q>{item.excerpt}</q></p>)}
        {entry.role === "ASSISTANT" && entry.proposal_id &&
          <button type="button" onClick={() => setSelected(entry.proposal_id!)}>{t("Review proposal")}</button>}
      </li>)}</ol>}
      {selected && <ProposalReview key={selected} id={selected} csrf={csrf} />}
      {run && <Timeline id={run} key={run} initial="QUEUED" csrf={csrf}
        onSettled={() => { void reload().catch(() => {}); }} />}
      {!archived && <form action={path} method="post" onSubmit={submit}>
        <p>{t("Selected source excerpts are sent to the configured provider.")}</p>
        <label htmlFor="assistant-action">{t("Action")}</label>
        <select id="assistant-action" name="action">
          <option value="ASK">{t("Ask about the evidence")}</option>
          <option value="ORGANIZE">{t("Organize a quotation")}</option>
          <option value="PROPOSE_REQUIREMENTS">{t("Propose requirements")}</option>
          <option value="DRAFT_QUESTIONS">{t("Draft supplier questions")}</option>
        </select>
        {sources.length > 0 && <label>
          {t("Source context")}
          <select name="source_ids" multiple>
            {sources.map((source) => <option value={source.id} key={source.id}>{source.label}</option>)}
          </select>
        </label>}
        <label htmlFor="assistant-message">{t("Message")}</label>
        <textarea id="assistant-message" name="message" maxLength={1000} required />
        <button disabled={busy}>{t("Ask assistant")}</button>
      </form>}
    </details>
  );
}
