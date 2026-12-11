"use client";

import { useLocale } from "./i18n";

import { type FormEvent, useEffect, useId, useState } from "react";
import { api, write } from "./client";
import type { SourceField } from "./sources";

export interface Rule {
  id: string;
  label: string;
  mandatory: boolean;
  field: string;
  operator: string;
  value?: unknown;
  unit?: string;
  rating?: string;
}

export interface Preference {
  field: string;
  direction: "MINIMIZE" | "MAXIMIZE";
}

export interface Requirements {
  id: string;
  number: number;
  fields: SourceField[];
  rules: Rule[];
  preferences: Preference[];
  reason: string;
}

const types = [
  ["text", "Text"], ["integer", "Whole number"], ["decimal", "Decimal"], ["boolean", "Yes or no"],
  ["enum", "List of choices"], ["money", "Monetary amount"], ["rated_capacity", "Rated capacity"],
];
const orders = [["eq", "Equals"], ["exists", "Is provided"], ["in", "Is one of"]];
const ratingOptions = ["COP", "PRP", "ESP", "LTP"];

function operators(type?: string) {
  if (type === "rated_capacity") return [["rated_capacity_at_least", "Rated capacity at least"], ...orders];
  if (["integer", "decimal", "money"].includes(type ?? "")) {
    return [["gte", "At least"], ["lte", "At most"], ...orders];
  }
  return orders;
}

function operand(type: string, value: string): unknown {
  const normalized = value.trim();
  if (type === "integer") {
    const number = Number(normalized);
    if (!/^-?\d+$/.test(normalized) || !Number.isSafeInteger(number)) throw new Error("Enter a whole number.");
    return number;
  }
  if (type === "boolean") {
    if (!["true", "false"].includes(normalized)) throw new Error("Enter true or false.");
    return normalized === "true";
  }
  if (type === "money") {
    const [amount, currency, extra] = normalized.split(/\s+/);
    if (!amount || !["USD", "EUR", "COP"].includes(currency) || extra) throw new Error("Enter a rate operand as amount followed by currency, such as 1000 USD.");
    return { amount, currency };
  }
  if (type === "rated_capacity") {
    const [amount, unit, rating, extra] = normalized.split(/\s+/);
    if (!amount || !["kW", "kVA"].includes(unit) || !ratingOptions.includes(rating) || extra) {
      throw new Error("Enter a capacity operand as amount, unit and rating, such as 1200 kW COP.");
    }
    return { amount, unit, rating };
  }
  if (!normalized) throw new Error("Enter a value for the rule.");
  return normalized;
}

function show(value: unknown): string {
  if (Array.isArray(value)) return value.map(show).join("\n");
  if (value && typeof value === "object" && "amount" in value) {
    const record = value as Record<string, string>;
    return [record.amount, record.currency ?? record.unit, record.rating].filter(Boolean).join(" ");
  }
  return value === undefined || value === null ? "" : String(value);
}

export function RequirementEditor({ caseId, version, current, csrf, onPublished, unresolved = [] }: {
  unresolved?: string[]; caseId: string; version: number; current: Requirements | null; csrf: string; onPublished: () => Promise<void>;
}) {
  const { t } = useLocale();
  const token = useId();
  const path = `/api/cases/${caseId}/requirements`;
  const [fields, setFields] = useState(current?.fields ?? []);
  const [rules, setRules] = useState(current?.rules ?? []);
  const [preferences, setPreferences] = useState(current?.preferences ?? []);
  const [values, setValues] = useState(() => Object.fromEntries((current?.rules ?? []).map(
    (rule) => [rule.id, show(rule.value)])));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!dirty) return;
    function warn(event: BeforeUnloadEvent) { event.preventDefault(); event.returnValue = ""; }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function fieldAt(index: number, patch: Partial<SourceField>) {
    setFields((old) => old.map((item, number) => number === index ? { ...item, ...patch } : item));
    setDirty(true);
  }
  function ruleAt(index: number, patch: Partial<Rule>) {
    setRules((old) => old.map((item, number) => number === index ? { ...item, ...patch } : item));
    setDirty(true);
  }

  async function publish(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const reason = form.get("reason");
    setBusy(true);
    setError("");
    try {
      const normalizedFields = fields.map(({ allowed_values, unit, ...field }) => ({
        ...field,
        ...(field.type === "enum" ? { allowed_values } : {}),
        ...(unit && ["integer", "decimal", "rated_capacity"].includes(field.type) ? { unit } : {}),
      }));
      const normalizedRules = rules.map(({ value: _ignored, unit, rating, ...rule }) => {
        const definition = fields.find((field) => field.key === rule.field);
        if (!definition) throw new Error("Choose a valid field for every rule.");
        if (rule.operator === "exists") return rule;
        const value = values[rule.id] ?? "";
        if (rule.operator === "rated_capacity_at_least") return { ...rule, unit, rating, value: value.trim() };
        return { ...rule, value: rule.operator === "in"
          ? value.split(/\r?\n/).filter((part) => part.trim()).map((part) => operand(definition.type, part))
          : operand(definition.type, value) };
      });
      await api(path, write(csrf, "POST", { fields: normalizedFields, rules: normalizedRules, preferences, reason, ...(unresolved.length ? { resolve_open_requirements: form.has("resolve-open") } : {}) }, version));
      setDirty(false);
      await onPublished();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("The requirements could not be published."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="requirements-form" action={path} method="post" onSubmit={publish}>
      {error && <p role="alert">{t(error)}</p>}
      {dirty && <p role="status">{t("Unpublished changes")}</p>}
      <h4>{t("Fields")}</h4>
      {fields.map((field, index) => <fieldset key={index}>
        <legend>{t("Field")} {index + 1}</legend>
        <label>{t("Field key")}
          <input required pattern="[a-z][a-z0-9_]{0,63}" value={field.key}
            onChange={(event) => fieldAt(index, { key: event.target.value })} />
        </label>
        <label>{t("Field label")}
          <input required maxLength={100} value={field.label} onChange={(event) => fieldAt(index, { label: event.target.value })} />
        </label>
        <label>{t("Field type")}
          <select value={field.type} onChange={(event) => fieldAt(index, { type: event.target.value })}>
            {types.map(([value, label]) => <option value={value} key={value}>{t(label)}</option>)}
          </select>
        </label>
        {["decimal", "integer"].includes(field.type) && <label>{t("Unit")}
          <input maxLength={24} value={field.unit ?? ""} onChange={(event) => fieldAt(index, { unit: event.target.value })} />
        </label>}
        {field.type === "enum" && <label>{t("Allowed choices, one per line")}
          <textarea rows={3} defaultValue={field.allowed_values?.join("\n")} required
            onChange={(event) => fieldAt(index, { allowed_values: event.target.value.split(/\r?\n/).filter(Boolean) })} />
        </label>}
        <label className="check-label"><input type="checkbox" checked={field.report_if_missing}
          onChange={(event) => fieldAt(index, { report_if_missing: event.target.checked })} /> {t("Report missing data")}</label>
        <button type="button" onClick={() => { setFields(fields.filter((_, item) => item !== index)); setDirty(true); }}>{t("Remove field")}</button>
      </fieldset>)}
      <button type="button" disabled={fields.length >= 64} onClick={() => {
        setFields([...fields, { key: "", label: "", type: "text", report_if_missing: true }]);
        setDirty(true);
      }}>{t("Add field")}</button>

      <h4>{t("Rules")}</h4>
      {rules.map((rule, index) => {
        const field = fields.find((item) => item.key === rule.field);
        return <fieldset key={rule.id}>
          <legend>{t("Rule")} {index + 1}</legend>
          <label>{t("Rule field")}
            <select required value={rule.field} onChange={(event) => {
              const target = fields.find((item) => item.key === event.target.value);
              ruleAt(index, { field: event.target.value, operator: operators(target?.type)[0][0],
                ...(target?.type === "rated_capacity" ? { unit: "kW", rating: "COP" } : {}) });
            }}>
              <option value="">{t("Select field")}</option>
              {fields.filter((item) => item.key).map((item, fieldIndex) =>
                <option key={fieldIndex} value={item.key}>{item.label || item.key}</option>)}
            </select>
          </label>
          <label>{t("Rule label")}
            <input required maxLength={200} value={rule.label} onChange={(event) => ruleAt(index, { label: event.target.value })} />
          </label>
          <label>{t("Operator")}
            <select value={rule.operator} onChange={(event) => ruleAt(index, { operator: event.target.value })}>
              {operators(field?.type).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
            </select>
          </label>
          {rule.operator === "rated_capacity_at_least" && <>
            <label>{t("Required unit")}
              <select value={rule.unit ?? "kW"} onChange={(event) => ruleAt(index, { unit: event.target.value })}>
                <option>kW</option><option>kVA</option>
              </select>
            </label>
            <label>{t("Required operating rating")}
              <select value={rule.rating ?? "COP"} onChange={(event) => ruleAt(index, { rating: event.target.value })}>
                {ratingOptions.map((item) => <option key={item}>{item}</option>)}
              </select>
            </label>
          </>}
          {rule.operator !== "exists" && <label>{rule.operator === "in" ? t("Rule values, one per line") : t("Rule value")}
            {rule.operator === "in"
              ? <textarea required value={values[rule.id] ?? ""} onChange={(event) => {
                setValues({ ...values, [rule.id]: event.target.value }); setDirty(true);
              }} />
              : <input required value={values[rule.id] ?? ""} onChange={(event) => {
                setValues({ ...values, [rule.id]: event.target.value }); setDirty(true);
              }} />}
          </label>}
          <label className="check-label"><input type="checkbox" checked={rule.mandatory}
            onChange={(event) => ruleAt(index, { mandatory: event.target.checked })} /> {t("Mandatory requirement")}</label>
          <button type="button" onClick={() => { setRules(rules.filter((_, item) => item !== index)); setDirty(true); }}>{t("Remove rule")}</button>
        </fieldset>;
      })}
      <button type="button" disabled={!fields.length || rules.length >= 64} onClick={() => {
        setRules([...rules, { id: crypto.randomUUID(), field: "", label: "", operator: "eq", mandatory: true }]);
        setDirty(true);
      }}>{t("Add rule")}</button>

      <h4>{t("Commercial preferences")}</h4>
      {preferences.map((preference, index) => <fieldset key={index}>
        <legend>{t("Preference")} {index + 1}</legend>
        <label>{t("Preference field")}
          <select required value={preference.field} onChange={(event) => {
            setPreferences(preferences.map((item, i) => i === index ? { ...item, field: event.target.value } : item));
            setDirty(true);
          }}>
            <option value="">{t("Select field")}</option>
            {fields.filter((field) => field.key && ["integer", "decimal", "money"].includes(field.type)).map(
              (field, fieldIndex) => <option key={fieldIndex} value={field.key}>{field.label || field.key}</option>)}
            {fields.some((field) => field.type === "money") && <option value="normalized_price">{t("Normalized price")}</option>}
          </select>
        </label>
        <label>{t("Preference direction")}
          <select value={preference.direction} onChange={(event) => {
            setPreferences(preferences.map((item, i) => i === index
              ? { ...item, direction: event.target.value === "MAXIMIZE" ? "MAXIMIZE" : "MINIMIZE" } : item));
            setDirty(true);
          }}>
            <option value="MINIMIZE">{t("Lower is preferred")}</option>
            <option value="MAXIMIZE">{t("Higher is preferred")}</option>
          </select>
        </label>
        <button type="button" onClick={() => { setPreferences(preferences.filter((_, item) => item !== index)); setDirty(true); }}>{t("Remove preference")}</button>
      </fieldset>)}
      <button type="button" disabled={preferences.length >= 8} onClick={() => {
        setPreferences([...preferences, { field: "", direction: "MINIMIZE" }]); setDirty(true);
      }}>{t("Add preference")}</button>
      <label htmlFor={token + "-reason"}>{t("Revision reason")}</label>
      <input id={token + "-reason"} name="reason" maxLength={1000} required onChange={() => setDirty(true)} />
      {unresolved.length > 0 && <label className="check-label">
        <input type="checkbox" name="resolve-open" required />{t("I resolved the open requirements above.")}
      </label>}
      <button disabled={busy || !fields.length}>{t("Save requirements for comparison")}</button>
    </form>
  );
}
