
import { useLocale } from "./i18n";
import { setupCapacity } from "./setup-number";
import { translate, type Locale } from "./messages";
export interface SourceField {
  key: string;
  label: string;
  type: string;
  report_if_missing: boolean;
  allowed_values?: string[];
  unit?: string;
}

export function Fields({ fields, initial = {}, prefix = "source-field", localized = false }: {
  fields: SourceField[]; initial?: Record<string, unknown>; prefix?: string; localized?: boolean;
}) {
  const { t, locale } = useLocale();
  const displayDecimal = (value: string) => localized && locale === "es" ? value.replace(".", ",") : value;
  return fields.map((field) => {
    const id = `${prefix}-${field.key}`;
    const value = initial[field.key];
    const components = value && typeof value === "object" ? value as Record<string, string> : {};
    const literal = value === undefined || value === null ? "" : String(value);
    const label = field.unit ? `${t(field.label)} (${t(field.unit)})` : t(field.label);
    if (field.type === "boolean" || field.type === "enum") {
      return <div className="field" key={id}>
        <label htmlFor={id}>{label}</label>
        <select id={id} name={field.key} defaultValue={literal}>
          <option value="">{t("Unknown")}</option>
          {(field.type === "boolean" ? ["true", "false"] : field.allowed_values ?? []).map((choice) =>
            <option key={choice} value={choice}>{field.type === "boolean" ? t(choice) : choice}</option>,
          )}
        </select>
      </div>;
    }
    if (field.type === "money" || field.type === "rated_capacity") {
      const money = field.type === "money";
      return <fieldset key={id}>
        <legend>{label}</legend>
        <label htmlFor={id}>{t(money ? "Amount" : "Capacity value")}</label>
        <input id={id} name={field.key} inputMode="decimal" maxLength={24} defaultValue={displayDecimal(components.amount ?? "")} />
        <label htmlFor={`${id}-unit`}>{money ? t("Currency") : t("Unit")}</label>
        <select id={`${id}-unit`} name={`${field.key}.unit`} defaultValue={components.currency ?? components.unit ?? (money ? "USD" : "kW")}>
          {(money ? ["USD", "EUR", "COP"] : ["kW", "kVA"]).map((choice) => <option key={choice}>{choice}</option>)}
        </select>
        {!money && <>
          <label htmlFor={`${id}-rating`}>{t("Operating rating")}</label>
          <select id={`${id}-rating`} name={`${field.key}.rating`} defaultValue={components.rating ?? "UNKNOWN"}>
            {["UNKNOWN", "COP", "PRP", "ESP", "LTP"].map((choice) => <option key={choice} value={choice}>{t(choice)}</option>)}
          </select>
        </>}
      </fieldset>;
    }
    return <div className="field" key={id}>
      <label htmlFor={id}>{label}</label>
      <input id={id} name={field.key} maxLength={field.type === "text" ? 4000 : 40}
        inputMode={field.type === "text" ? "text" : field.type === "integer" ? "numeric" : "decimal"} defaultValue={field.type === "decimal" ? displayDecimal(literal) : literal} />
    </div>;
  });
}

export function captureFields(form: FormData, fields: SourceField[], locale: Locale, localized = false) {
  return Object.fromEntries(fields.map((field) => {
    const supplied = String(form.get(field.key));
    if (supplied.trim() === "") return [field.key, null];
    const decimal = () => {
      if (!localized) return supplied;
      const trimmed = supplied.trim();
      const negative = field.type === "decimal" && trimmed.startsWith("-");
      const value = setupCapacity(negative ? trimmed.slice(1) : trimmed, locale);
      if (!value) throw new Error(translate(locale, "{field} requires a valid number.", { field: translate(locale, field.label) }));
      return negative ? "-" + value : value;
    };
    switch (field.type) {
      case "integer": {
        const number = Number(supplied);
        if (!/^-?\d+$/.test(supplied) || !Number.isSafeInteger(number)) {
          throw new Error(translate(locale, "{field} requires a whole number.", { field: translate(locale, field.label) }));
        }
        return [field.key, number];
      }
      case "boolean":
        return [field.key, supplied === "true"];
      case "money":
        return [field.key, { amount: decimal(), currency: form.get(`${field.key}.unit`) }];
      case "rated_capacity":
        return [field.key, { amount: decimal(), unit: form.get(`${field.key}.unit`), rating: form.get(`${field.key}.rating`) }];
      case "decimal":
        return [field.key, decimal()];
      default:
        return [field.key, supplied];
    }
  }));
}

