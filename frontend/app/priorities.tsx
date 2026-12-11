"use client";

import { useEffect, useRef, useState } from "react";
import { type SourceField } from "./field-values";
import { useLocale } from "./i18n";
import { translate, type Locale } from "./messages";
import { type Preference, type Rule } from "./requirements-editor";
import { LoadingStatus } from "./loading-status";

const directionLabels = { MINIMIZE: "Lower {field}", MAXIMIZE: "Higher {field}" } as const;

export function priorityLabel(locale: Locale, label: string, direction: Preference["direction"], display?: string) {
  return display ? translate(locale, display)
    : translate(locale, directionLabels[direction], { field: translate(locale, label) });
}

function priorityOptions(fields: SourceField[]) {
  const money = fields.filter((field) => field.type === "money");
  const price = money.find((field) => field.key === "price") ?? (money.length === 1 ? money[0] : undefined);
  const delivery = fields.filter((field) => field.type === "integer" &&
    /^(?:days?|d[ií]as?)?$/i.test(field.unit ?? "") && /deliver|lead[ _-]time|entrega/i.test(`${field.key} ${field.label}`));
  const deliveryKey = (delivery.find((field) => field.key === "delivery_days") ?? (delivery.length === 1 ? delivery[0] : undefined))?.key;
  const options = fields.filter((field) => ["money", "integer", "decimal"].includes(field.type))
    .flatMap((field) => (["MINIMIZE", "MAXIMIZE"] as const).map((direction) => ({
      field: field === price && !fields.some((entry) => entry.key === "normalized_price") ? "normalized_price" : field.key,
      original: field.key,
      direction,
      label: field === price ? "Comparable price" : field.label,
      display: direction !== "MINIMIZE" ? undefined
        : field === price ? "Lowest comparable price" : field.key === deliveryKey ? "Fastest delivery" : undefined,
    })));
  const suggested = ["Lowest comparable price", "Fastest delivery"].flatMap((label) =>
    options.filter((option) => option.display === label).map(({ field, direction }) => ({ field, direction })));
  return { options, suggested };
}

export function PrioritiesDialog({ fields, rules, preferences, currency, editing = false, pendingPreferences, onBack, onSave }: {
  fields: SourceField[]; rules: Rule[]; preferences: Preference[]; currency: string; editing?: boolean;
  pendingPreferences?: Preference[];
  onBack: (preferences: Preference[]) => void; onSave: (preferences: Preference[]) => Promise<void>;
}) {
  const { t, locale } = useLocale();
  const { options, suggested } = priorityOptions(fields);
  const [priorities, setPriorities] = useState(() => pendingPreferences ?? (preferences.length ? preferences.map((preference) => ({
    ...preference, field: options.find((option) => option.original === preference.field)?.field ?? preference.field,
  })) : suggested));
  const [suggestion, setSuggestion] = useState(!pendingPreferences && !preferences.length && Boolean(suggested.length));
  const [choice, setChoice] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const lock = useRef(false);

  useEffect(() => {
    const node = dialog.current;
    node?.showModal();
    heading.current?.focus();
    return () => node?.close();
  }, []);

  const key = (item: Preference) => `${item.field}:${item.direction}`;
  const available = options.filter((option) => !priorities.some((item) => item.field === option.field));
  const selected = available.find((item) => key(item) === choice);
  const display = priorities.map((item) => options.find((option) => key(option) === key(item)));
  const labels = display.map((item) => item && priorityLabel(locale, item.label, item.direction, item.display));
  const first = display[0]?.display;
  const second = display[1]?.display;
  const description = priorities.length === 2 && first === "Lowest comparable price" && second === "Fastest delivery"
    ? t("We’ll choose the lowest price among eligible offers first. If two offers cost the same, we’ll prefer the fastest delivery.")
    : priorities.length === 2 && first === "Fastest delivery" && second === "Lowest comparable price"
      ? t("We’ll choose the fastest delivery among eligible offers first. If two offers have the same delivery time, we’ll prefer the lowest price.")
      : priorities.length === 1 ? t("We’ll rank eligible offers by {criterion}.", { criterion: labels[0] ?? "" })
      : priorities.length > 1 ? t("We’ll rank eligible offers first by {criterion}. Each following priority only breaks a tie on the priorities above it.", { criterion: labels[0] ?? "" })
      : t(available.length ? "Choose at least one priority before continuing." : "Add a numeric or price detail to your requirements before choosing priorities.");

  function update(items: Preference[]) {
    setPriorities(items);
    setSuggestion(false);
    setError("");
  }

  function move(index: number, shift: number) {
    const next = index + shift;
    if (next < 0 || next >= priorities.length) return;
    const items = [...priorities];
    [items[index], items[next]] = [items[next], items[index]];
    update(items);
  }

  async function save() {
    if (lock.current || !priorities.length) return;
    lock.current = true;
    setSaving(true);
    setError("");
    try {
      await onSave(priorities);
    } catch {
      setError("We couldn’t save your priorities. Your choices are still here. Try again.");
    } finally {
      lock.current = false;
      setSaving(false);
    }
  }

  return <dialog className="priorities-dialog" ref={dialog} aria-labelledby="priorities-title" aria-describedby="priorities-intro"
    onCancel={(event) => { event.preventDefault(); if (!lock.current) onBack(priorities); }}>
    <div className="priorities-content">
      <header>
        <h2 id="priorities-title" ref={heading} tabIndex={-1}>{t("What matters most for this purchase?")}</h2>
        <p id="priorities-intro">{t("First we check the mandatory requirements. Then we rank eligible offers using your priorities.")}</p>
      </header>
      <ul className="priorities-summary">
        {rules.filter((rule) => rule.mandatory).map((rule) => <li key={rule.id}>
          {rule.operator === "rated_capacity_at_least"
            ? t("Minimum capacity: {capacity}", { capacity: `${formatCapacity(String(rule.value), locale)} ${rule.unit} ${rule.rating}` })
            : t(rule.label)}
        </li>)}
        <li>{t("We’ll compare prices in {currency}", { currency })}</li>
      </ul>
      <div className="priorities-list-heading">
        <h3>{t("Priorities")}</h3>
        {suggestion && <small>{t("Suggestion")}</small>}
      </div>
      <ol className="priorities-list">
        {priorities.map((item, index) => <li key={item.field}>
          <div><small>{t("Priority {number}", { number: index + 1 })}</small><strong>{labels[index]}</strong></div>
          <div className="priorities-order" role="group" aria-label={labels[index]}>
            <button type="button" className="quiet-button" disabled={saving} aria-disabled={index === 0} onClick={() => move(index, -1)}>{t("Move priority up")}</button>
            <button type="button" className="quiet-button" disabled={saving} aria-disabled={index === priorities.length - 1} onClick={() => move(index, 1)}>{t("Move priority down")}</button>
            <button type="button" className="quiet-button" disabled={saving} onClick={() => {
              update(priorities.filter((_, position) => position !== index));
              requestAnimationFrame(() => document.getElementById("priority-criterion")?.focus());
            }}>{t("Remove")}</button>
          </div>
        </li>)}
      </ol>
      <div className="priorities-explanation">
        <p role="status">{description}</p>
        <small>{t("If offers use other currencies, we’ll show the applied exchange rate in the comparison.")}</small>
      </div>
      {available.length > 0 && priorities.length < 8 && <div className="priorities-add">
        <label htmlFor="priority-criterion">{t("Criterion")}
          <select id="priority-criterion" value={choice} disabled={saving} onChange={(event) => setChoice(event.target.value)}>
            <option value="">{t("Choose a criterion")}</option>
            {available.map((item) => <option key={key(item)} value={key(item)}>
              {priorityLabel(locale, item.label, item.direction, item.display)}
            </option>)}
          </select>
        </label>
        <button type="button" className="quiet-button" disabled={!selected || saving} onClick={() => {
          if (!selected) return;
          update([...priorities, { field: selected.field, direction: selected.direction }]);
          setChoice("");
          requestAnimationFrame(() => (document.getElementById("priority-criterion") ?? document.getElementById("save-priorities"))?.focus());
        }}>{t("Add criterion")}</button>
      </div>}
    </div>
    <footer className="priorities-actions">
      {(error || saving) && <div className="priorities-feedback">
        {error && <p role="alert">{t(error)}</p>}
        {saving && <LoadingStatus label={t("Saving priorities…")} />}
      </div>}
      <button type="button" className="quiet-button" disabled={saving} onClick={() => onBack(priorities)}>{t("Back")}</button>
      <button type="button" className="accent-action" id="save-priorities" disabled={saving || !priorities.length} onClick={() => void save()}>
        {t(editing ? "Save priorities" : "Save priorities and continue")}
      </button>
    </footer>
  </dialog>;
}

export function formatCapacity(value: string, locale: Locale) {
  const [units, decimals] = value.split(".");
  const [group, point] = locale === "es" ? [".", ","] : [",", "."];
  const grouped = units.replace(/\B(?=(\d{3})+(?!\d))/g, group);
  return decimals ? grouped + point + decimals : grouped;
}
