import type { Locale } from "./messages";

export function setupCapacity(input: string, locale: Locale): string | undefined {
  const text = input.trim();
  const notation = locale === "es"
    ? /^(0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:\.[0-9]{3})+)(?:,([0-9]+))?$/
    : /^(0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.([0-9]+))?$/;
  const match = notation.exec(text);
  if (!match) return;
  const whole = match[1].replaceAll(locale === "es" ? "." : ",", "");
  const canonical = match[2] === undefined ? whole : `${whole}.${match[2]}`;
  if (canonical.length <= 24) return canonical;
}

export function purchaseTitle(purchase: string) {
  const headline = purchase.trim().split(/(?<=[.!?])\s+|\n/, 1)[0].replace(/[.!?]$/, "").trim();
  if (headline.length <= 160) return headline;
  const boundary = headline.lastIndexOf(" ", 160);
  return headline.slice(0, boundary > 0 ? boundary : 160);
}
