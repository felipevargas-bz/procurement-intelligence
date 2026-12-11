"use client";

import { LoadingStatus } from "./loading-status";
import { useLocale } from "./i18n";

import { useEffect, useRef, useState } from "react";
import { translate, type Locale } from "./messages";
import { api, write } from "./client";

interface EventEntry {
  sequence: number;
  event: string;
  stage: string | null;
  state: string;
  error_code: string | null;
  created_at: string;
}

interface Run {
  id: string;
  state: string;
  stage: string | null;
  attempt_count: number;
  error: { detail: string } | null;
  extraction_status?: string | null;
  allowed_actions: string[];
}

const labels: Record<string, string> = {
  QUEUED: "Queued",
  RUNNING: "Processing",
  WAITING_RETRY: "Waiting to retry",
  WAITING_REVIEW: "Ready for manual review",
  FAILED: "Processing failed",
  QUARANTINED: "Quarantined",
  CANCELLED: "Cancelled",
  SUCCEEDED: "Completed",
  STAGE_SKIPPED: "Stage skipped",
  OWNER_CONFIRMED: "Confirmed by the owner",
  RETRY_REQUESTED: "Retry requested",
  REVIEW_REQUIRED: "Review required",
  CHECKPOINT_INVALID: "Saved step needs to be repeated",
};
const stages: Record<string, string> = {
  SCAN: "File safety check",
  PARSE: "Reading document",
  OCR: "OCR",
  PARSE_OCR: "Reading the document and image text",
  EXTRACT: "Extracting quotation details",
  PREPARE_SETUP: "Preparing requirements",
  REVIEW_PREPARATION: "Review preparation",
};
const active = new Set(["QUEUED", "RUNNING", "WAITING_RETRY"]);

function eventLabel(entry: EventEntry, locale: Locale) {
  const stage = entry.stage ? translate(locale, stages[entry.stage] ?? entry.stage.replaceAll("_", " ").toLowerCase()) : null;
  const event = entry.event;
  if (stage && event === "STAGE_NOT_APPLICABLE") return translate(locale, "{stage} not applicable", { stage });
  if (stage && event === "STAGE_STARTED") return translate(locale, "{stage} started", { stage });
  if (stage && event === "STAGE_SUCCEEDED") return translate(locale, "{stage} completed", { stage });
  if (stage && event === "STAGE_FAILED") return translate(locale, "{stage} failed", { stage });
  if (event === "CLAIMED" || event === "LEASE_RECOVERED") return translate(locale, "Worker started");
  return translate(locale, labels[event] ?? event.replaceAll("_", " ").toLowerCase());
}

export function Timeline({ id, initial, csrf, onSettled, onDocumentRead, readOnly = false, compact = false }: {
  readOnly?: boolean; compact?: boolean; id: string; initial: string; csrf: string; onSettled: () => void; onDocumentRead?: () => void;
}) {
  const { t, locale } = useLocale();
  const [run, setRun] = useState<Run>();
  const [events, setEvents] = useState<EventEntry[]>([]);
  const [connectionError, setConnectionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const cursor = useRef(0);
  const prior = useRef(initial);
  const settled = useRef(onSettled);
  const documentRead = useRef(onDocumentRead);
  useEffect(() => { settled.current = onSettled; }, [onSettled]);
  useEffect(() => { documentRead.current = onDocumentRead; }, [onDocumentRead]);
  const path = `/api/runs/${id}`;

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      if (document.hidden) {
        timer = setTimeout(poll, 2000);
        return;
      }
      try {
        const [status, history] = await Promise.all([
          api<Run>(path),
          api<{ items: EventEntry[]; has_more: boolean }>(`${path}/events?after_sequence=${cursor.current}`),
        ]);
        if (cancelled) return;
        setConnectionError("");
        setRun(status);
        if (history.items.length) {
          cursor.current = history.items.at(-1)!.sequence;
          setEvents((previous) => [...previous, ...history.items]);
          if (active.has(status.state) && history.items.some((entry) =>
            entry.stage === "PARSE_OCR" && entry.event === "STAGE_SUCCEEDED")) documentRead.current?.();
        }
        if (prior.current !== status.state && !active.has(status.state)) settled.current();
        prior.current = status.state;
        if (history.has_more || active.has(status.state)) timer = setTimeout(poll, history.has_more ? 0 : 2000);
      } catch {
        if (cancelled) return;
        setConnectionError("Connection interrupted. The last saved status is shown.");
        timer = setTimeout(poll, 4000);
      }
    }
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [path, refresh]);

  async function act(action: string) {
    setBusy(true);
    try {
      await api(`${path}/${action}`, write(csrf, "POST", {}));
      if (action === "rescan") settled.current();
      else setRefresh((value) => value + 1);
    } catch (failure) {
      setConnectionError(failure instanceof Error ? failure.message : t("The requested action failed."));
    } finally {
      setBusy(false);
    }
  }

  const state = run?.state ?? initial;
  const timeline = (
    <section className="processing-timeline" aria-label={t("Processing timeline")}>
      {active.has(state) && !compact && !connectionError
        ? <LoadingStatus label={t(labels[state] ?? state)} />
        : <p role="status">{t(labels[state] ?? state)}</p>}
      {run?.extraction_status === "UNAVAILABLE" && <p>{t("AI is unavailable. The original is saved and you can review it manually.")}</p>}
      {run?.extraction_status === "FAILED" && <p>{t("AI could not establish the details. Review the saved source and enter the values you can verify.")}</p>}
      {run?.extraction_status === "PARTIAL" && <p>{t("Some details were extracted. Check the saved source for the remaining values.")}</p>}
      {run?.stage && active.has(state) && <p>{t(stages[run.stage] ?? run.stage)} · {t("Attempt")} {run.attempt_count}</p>}
      {!readOnly && run?.error && <p>{t(run.error.detail)} {run.error.detail === "The provider did not confirm the outcome." && t("Retrying may incur another charge.")} {t("The original remains stored. Reference {id}.", { id })}</p>}
      {connectionError && <p role="alert">{t(connectionError)}</p>}
      {!readOnly && run?.allowed_actions.includes("retry") && <button type="button" disabled={busy}
        onClick={() => void act("retry")}>{t("Retry processing")}</button>}
      {!readOnly && run?.allowed_actions.includes("rescan") && <button type="button" disabled={busy}
        onClick={() => void act("rescan")}>{t("Scan stored file again")}</button>}
      {!readOnly && run?.allowed_actions.includes("cancel") && active.has(state) && <button type="button" disabled={busy}
        onClick={() => void act("cancel")}>{t("Cancel processing")}</button>}
      {events.length > 0 && <details>
        <summary>{t("Processing events")}</summary>
        <ol>{events.map((entry) => <li key={entry.sequence}>
          {eventLabel(entry, locale)} · <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleTimeString(locale)}</time>
        </li>)}</ol>
      </details>}
    </section>
  );
  return compact ? <details><summary>{t("Processing timeline")}</summary>{timeline}</details> : timeline;
}
