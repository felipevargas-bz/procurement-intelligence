"use client";

import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useId, useState } from "react";
import { ApiError, api, write } from "./client";
import { rateSource, rateText, type CrossRate, type RateBasis } from "./comparison-result";
import { Timeline } from "./timeline";

export interface Rate {
  id: string;
  mode: "PROVIDED" | "MANUAL" | "EXTERNAL";
  base_currency: string;
  quote_currency: string;
  rate: string;
  effective_date: string | null;
  source_note: string;
}

const modes = { PROVIDED: "Provided rate", MANUAL: "Enter a rate", EXTERNAL: "Live ECB reference" };
const currencies = ["USD", "EUR", "COP"];
const pairKey = (rate: Rate) => [rate.base_currency, rate.quote_currency].sort().join("/");

function normalizeRate(input: string) {
  const text = input.trim();
  // A single separator before a three-digit group can also mean thousands.
  if (/^[1-9][0-9]{0,2}[.,][0-9]{3}$/.test(text)) {
    return { error: "This rate could be read two ways. Remove any thousands separator, or add a trailing zero if you mean a decimal." } as const;
  }
  if (!/^(?:0|[1-9][0-9]{0,17})(?:[.,][0-9]{1,8})?$/.test(text)) {
    return { error: "Enter a rate greater than zero with up to eight decimal places and no thousands separators." } as const;
  }
  const digits = text.replace(/[.,]/, "").replace(/^0+/, "");
  if (!digits || digits.length > 18) {
    return { error: "Enter a rate greater than zero with at most 18 significant digits." } as const;
  }
  return { value: text.replace(",", ".") } as const;
}

export function ExchangeRates({ caseId, csrf, archived, selected, onSelect, basis, applied, crosses, extraIds, onExtra, disabled, manualRequest }: {
  basis?: RateBasis | null;
  applied?: RateBasis[]; crosses?: CrossRate[]; extraIds?: string[]; onExtra?: (ids: string[]) => void;
  disabled?: boolean; manualRequest?: { base?: string; quote: string };
  caseId: string; csrf: string; archived: boolean; selected?: string; onSelect: (id: string) => void;
}) {
  const { t, locale } = useLocale();
  const path = `/api/cases/${caseId}/fx-snapshots`;
  const [rates, setRates] = useState<Rate[]>([]);
  const [mode, setMode] = useState<Rate["mode"]>("PROVIDED");
  const [run, setRun] = useState<string>();
  const [error, setError] = useState("");
  const [rateError, setRateError] = useState("");
  const rateErrorId = useId();
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (manualRequest) setMode("MANUAL"); }, [manualRequest]);

  useEffect(() => {
    let mounted = true;
    api<{ items: Rate[] }>(path).then(
      (value) => { if (mounted) setRates(value.items); },
      (failure: Error) => { if (mounted) setError(failure.message); },
    );
    return () => { mounted = false; };
  }, [path, selected]);

  async function refresh() {
    setRates((await api<{ items: Rate[] }>(path)).items);
  }

  function selectRate(id: string, saved?: Rate) {
    const rate = saved ?? rates.find((item) => item.id === id);
    const previous = rates.find((item) => item.id === selected);
    if (rate && onExtra) {
      const extras = (extraIds ?? []).filter((value) => rates.some((item) => item.id === value && pairKey(item) !== pairKey(rate)));
      if (saved && previous && pairKey(previous) !== pairKey(rate)) extras.push(previous.id);
      onExtra([...new Set(extras)]);
    }
    onSelect(id);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || disabled) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    setError("");
    setRateError("");
    const rate = mode === "EXTERNAL" ? undefined : normalizeRate(String(fields.get("rate") ?? ""));
    if (rate?.error) {
      setRateError(rate.error);
      (form.elements.namedItem("rate") as HTMLInputElement)?.focus();
      return;
    }
    const payload = mode === "EXTERNAL"
      ? { mode, provider: "ECB", base_currency: "EUR", quote_currency: "USD" }
      : {
        mode, base_currency: fields.get("base_currency"), quote_currency: fields.get("quote_currency"),
        rate: rate?.value, source_note: fields.get("source_note"),
        effective_date: fields.get("effective_date") || null,
      };
    setBusy(true);
    try {
      const result = await api<Rate | { run_id: string }>(path, write(csrf, "POST", payload));
      if ("run_id" in result) setRun(result.run_id);
      else {
        await refresh();
        selectRate(result.id, result);
      }
      form.reset();
    } catch (failure) {
      if (mode === "EXTERNAL") {
        setError(failure instanceof Error ? failure.message : "Exchange rate request failed.");
      } else if (failure instanceof ApiError && failure.status === 422) {
        setError("Check the currencies, effective date and source note, then try saving the rate again.");
      } else {
        setError("The exchange rate could not be saved. Try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  const chosen = rates.find((rate) => rate.id === selected);
  const availableExtras = rates.filter((rate) => !chosen || pairKey(rate) !== pairKey(chosen));
  const savedResult = basis !== undefined;
  const displayed = savedResult ? basis : chosen;
  const selectionDiffers = savedResult && selected !== undefined && (selected || undefined) !== basis?.id;
  return (
    <details id="comparison-exchange-rates" className="comparison-rate">
      <summary>
        <span className="comparison-rate-value">
          <span>{t(savedResult ? "Rate used in comparison" : "Exchange rate")}</span>
          {(applied?.length ? applied : displayed ? [displayed] : []).map((rate) => <span className="comparison-rate-value" key={rate.id ?? rate.base_currency}>
            <strong>{rateText(rate, locale)}</strong>
            <span>{t(rateSource(rate))} · {rate.effective_date ?? t("Reference date not supplied")}</span>
          </span>)}
          {crosses?.map((rate) => <span key={rate.base_currency}>{t("Derived exchange rate")} · {rateText(rate, locale)}</span>)}
          {selectionDiffers && <span>{t("Rate for next comparison")} · {chosen ? rateText(chosen, locale) : t("No exchange rate selected")}</span>}
        </span>
        <span className="comparison-rate-action">{t(archived ? "View rate details" : "Change")} </span>
      </summary>
      {error && <p role="alert">{t(error)}</p>}
      {rates.length > 0 && <>
        <label htmlFor="chosen-rate">{t("Rate for the next comparison")}</label>
        <select id="chosen-rate" disabled={disabled} value={selected ?? ""} onChange={(event) => selectRate(event.target.value)}>
          <option value="">{t("No exchange rate selected")}</option>
          {rates.map((item) => <option key={item.id} value={item.id}>
            {t(modes[item.mode])} · 1 {item.base_currency} = {locale === "es" ? item.rate.replace(".", ",") : item.rate} {item.quote_currency}
            {item.effective_date ? ` · ${item.effective_date}` : ""}
          </option>)}
        </select>
        {onExtra && availableExtras.length > 0 && <fieldset disabled={disabled}>
          <legend>{t("Additional exchange rates")}</legend>
          {availableExtras.map((item) => <label key={item.id}>
            <input type="checkbox" checked={extraIds?.includes(item.id) ?? false} onChange={(event) => {
              const differentPairs = (extraIds ?? []).filter((id) => rates.some((rate) => rate.id === id && pairKey(rate) !== pairKey(item)));
              onExtra(event.target.checked ? [...differentPairs, item.id] : differentPairs);
            }} /> {rateText(item, locale)} · {t(rateSource(item))}
          </label>)}
        </fieldset>}
        {(displayed || chosen) && <p>{(chosen ?? displayed)?.effective_date
          ? `${t("Effective date")} ${(chosen ?? displayed)?.effective_date}` : t("Reference date not supplied")}</p>}
        {chosen?.source_note && <p>{chosen.source_note}</p>}
      </>}
      {run && <Timeline key={run} id={run} initial="QUEUED" csrf={csrf}
        onSettled={() => { void (async () => {
          const saved = await api<{ state: string; result_ref: string | null }>(`/api/runs/${run}`);
          await refresh();
          if (saved.state === "SUCCEEDED" && saved.result_ref) {
            selectRate(saved.result_ref, await api<Rate>(`/api/fx-snapshots/${saved.result_ref}`));
          }
        })().catch((failure: Error) => setError(failure.message)); }} />}
      {!archived && <form action={path} method="post" onSubmit={save}>
        <fieldset disabled={disabled || busy}>
        <label htmlFor="rate-mode">{t("Rate source")}</label>
        <select id="rate-mode" value={mode}
          onChange={(event) => {
            setMode(event.target.value as Rate["mode"]);
            setRateError("");
            setError("");
          }}>
          {Object.entries(modes).map(([key, label]) => <option key={key} value={key}>{t(label)}</option>)}
        </select>
        {mode === "EXTERNAL" ? <p>{t("Retrieve the latest published EUR/USD reference rate.")}</p> : <>
          <label htmlFor="rate-base">{t("Base currency")}</label>
          <select key={manualRequest?.base ?? "base"} id="rate-base" name="base_currency" defaultValue={manualRequest?.base ?? "EUR"}>{currencies.map((item) => <option key={item}>{item}</option>)}</select>
          <label htmlFor="rate-quote">{t("Quote currency")}</label>
          <select key={manualRequest?.quote ?? "quote"} id="rate-quote" name="quote_currency" defaultValue={manualRequest?.quote ?? "USD"}>{currencies.map((item) => <option key={item}>{item}</option>)}</select>
          <label htmlFor="rate">{t("Rate")}</label>
          <input id="rate" name="rate" inputMode="decimal" aria-required="true"
            aria-invalid={rateError ? true : undefined} aria-describedby={rateError ? rateErrorId : undefined}
            onChange={() => setRateError("")} />
          {rateError && <p className="field-error" id={rateErrorId} role="alert">{t(rateError)}</p>}
          <label htmlFor="rate-date">{t("Effective date")}</label>
          <input id="rate-date" name="effective_date" type="date" required={mode === "MANUAL"} />
          <label htmlFor="rate-note">{t("Source note")}</label>
          <input id="rate-note" name="source_note" maxLength={1000} required />
        </>}
        <button disabled={busy}>{mode === "EXTERNAL" ? t("Retrieve ECB rate") : t("Save rate snapshot")}</button>
        </fieldset>
      </form>}
    </details>
  );
}
