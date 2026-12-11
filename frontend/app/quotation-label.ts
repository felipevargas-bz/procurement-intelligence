import { translate, type Locale } from "./messages";

export function quotationLabel(locale: Locale, label: string | null | undefined, style?: string | null) {
  if (style === "reference" && label) {
    if (/^(?:offer|quote|quotation|option|cotizaci[oó]n|oferta|opci[oó]n)\s+/i.test(label)) {
      label = label.replace(/^[^\s]+\s+/, "");
    }
    return translate(locale, "Quotation {label}", { label });
  }
  if (style === "untitled") return translate(locale, "Untitled quotation");
  return label || translate(locale, "Review quotation");
}

export function sourceLabel(locale: Locale, record: { label: string; label_key?: string | null }) {
  return record.label_key ? translate(locale, record.label_key) : record.label;
}
