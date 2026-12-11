"use client";

import { useLocale } from "./i18n";

import { useState } from "react";
import { api } from "./client";

interface Status {
  database: string;
  owner: string;
  worker?: { state: string; queued: number };
  scanner?: { state: string; detail?: string };
  parser?: { state: string };
  provider?: { state: string; kind?: string; model?: string; vision?: boolean; observed_at?: string };
  storage?: { state: string };
  recent_failure?: { id: string; error_code: string; detail?: string };
}

export function SystemStatus() {
  const { t, locale } = useLocale();
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState("");

  async function refresh() {
    try {
      setStatus(await api<Status>("/api/system/status"));
      setError("");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("Status unavailable."));
    }
  }

  return <details className="system-status" onToggle={(event) => { if (event.currentTarget.open) void refresh(); }}>
    <summary>{t("Settings and status")}</summary>
    <div className="system-status-content">
    {error && <p role="alert">{t(error)}</p>}
    {!status && !error && <p role="status">{t("Loading system status…")}</p>}
    {status && <dl>
      <dt>{t("Database")}</dt><dd>{t(status.database)}</dd>
      <dt>{t("Owner account")}</dt><dd>{status.owner}</dd>
      {status.worker && <><dt>{t("Worker")}</dt><dd>{t(status.worker.state)} · {t("{count} queued", { count: status.worker.queued })}</dd></>}
      {status.scanner && <><dt>{t("Antivirus")}</dt><dd>{t(status.scanner.state)}{status.scanner.detail && ` · ${t(status.scanner.detail)}`}</dd></>}
      {status.parser && <><dt>{t("Offline parser")}</dt><dd>{t(status.parser.state)}</dd></>}
      {status.provider && <>
        <dt>{t("Structured provider")}</dt>
        <dd>{t(status.provider.state)}{status.provider.kind === "gemini" && " · Gemini"}
          {status.provider.model && ` · ${status.provider.model}`}
          {status.provider.vision && ` · ${t("Vision configured")}`}</dd>
        {status.provider.observed_at && <>
          <dt>{t("Last worker observation")}</dt>
          <dd><time dateTime={status.provider.observed_at}>{new Date(status.provider.observed_at).toLocaleString(locale)}</time></dd>
        </>}
      </>}
      {status.storage && <><dt>{t("Private storage")}</dt><dd>{t(status.storage.state)}</dd></>}
      {status.recent_failure && <><dt>{t("Most recent failure")}</dt>
        <dd>{t(status.recent_failure.detail ?? "Processing requires attention.")}
          <br />{status.recent_failure.error_code} · {t("Reference")} {status.recent_failure.id}</dd></>}
    </dl>}
    <button type="button" onClick={() => void refresh()}>{t("Refresh system status")}</button>
    </div>
  </details>;
}
