"use client";

import { createContext, useContext, useState, type ReactNode } from "react";
import { translate, type Locale } from "./messages";

const LocaleContext = createContext<{ locale: Locale; selectLocale: (locale: Locale) => void }>({
  locale: "en",
  selectLocale: () => {},
});

export function LocaleProvider({ initialLocale, children }: { initialLocale: Locale; children: ReactNode }) {
  const [locale, setLocale] = useState(initialLocale);

  function selectLocale(next: Locale) {
    setLocale(next);
    document.documentElement.lang = next;
    const secure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `pi_locale=${next}; Path=/; Max-Age=31536000; SameSite=Lax${secure}`;
  }

  return <LocaleContext.Provider value={{ locale, selectLocale }}>{children}</LocaleContext.Provider>;
}

export function useLocale() {
  const { locale, selectLocale } = useContext(LocaleContext);
  return {
    locale,
    selectLocale,
    t: (message: string, values?: Record<string, string | number>) => translate(locale, message, values),
  };
}

export function LanguageSelector() {
  const { locale, selectLocale } = useLocale();
  return <select className="language-selector" aria-label={locale === "es" ? "Idioma" : "Language"}
    value={locale} onChange={(event) => selectLocale(event.target.value === "es" ? "es" : "en")}>
    <option value="en" lang="en">English</option>
    <option value="es" lang="es">Español</option>
  </select>;
}
