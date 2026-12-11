import type { SourceField } from "./field-values";
import { translate, type Locale } from "./messages";

function decimal(value: string, locale: Locale) {
  const [whole, fraction] = value.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, locale === "es" ? "." : ",");
  return fraction === undefined ? grouped : grouped + (locale === "es" ? "," : ".") + fraction;
}

export function businessValue(value: unknown, field?: SourceField, locale: Locale = "en"): string {
  if (value === null || value === undefined) return translate(locale, "Not provided");
  if (typeof value === "boolean") return translate(locale, value ? "Yes" : "No");
  if (typeof value === "number" || field?.type === "decimal" && typeof value === "string") {
    return `${decimal(String(value), locale)}${field?.unit ? " " + translate(locale, field.unit) : ""}`;
  }
  if (typeof value === "string") return value;
  if (typeof value === "object" && "amount" in value && typeof value.amount === "string") {
    const amount = decimal(value.amount, locale);
    if ("currency" in value && typeof value.currency === "string") return `${value.currency} ${amount}`;
    if ("unit" in value && typeof value.unit === "string") {
      return `${amount} ${value.unit}${"rating" in value && typeof value.rating === "string"
        ? value.rating === "UNKNOWN" ? " · " + translate(locale, "rating not provided") : " " + value.rating : ""}`;
    }
  }
  return translate(locale, "Needs review");
}

export function findingCopy(finding: { code?: string; field?: string; detail: string }, fields: SourceField[], locale: Locale = "en") {
  const field = fields.find((item) => item.key === finding.field);
  const name = field ? translate(locale, field.label) : undefined;
  const detail = translate(locale, finding.detail);
  if (finding.code === "FIELD_MISSING" && name) return translate(locale, "{field} was not established in the reviewed quotation.", { field: name });
  if (finding.code === "FIELD_CONFLICT" && name) return translate(locale, "The available readings disagree about {field}.", { field: name });
  if (finding.code === "RULE_UNKNOWN") return translate(locale, "The quote does not establish this condition: {detail}.", { detail });
  if (finding.code === "RULE_FAIL") return translate(locale, "The quote does not meet this condition: {detail}.", { detail });
  if (locale === "es" && finding.code === "REVIEW_NEEDED" && name) return translate(locale, "Review the original quotation to establish {field}.", { field: name });
  return detail;
}
