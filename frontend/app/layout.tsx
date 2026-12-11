import type { Metadata } from "next";
import { cookies } from "next/headers";
import { LocaleProvider } from "./i18n";
import localFont from "next/font/local";
import type { ReactNode } from "react";
import "./styles.css";

export const metadata: Metadata = { title: "Procurement Intelligence" };

const dmSans = localFont({
  src: "./fonts/dm-sans-latin.woff2",
  weight: "400 700",
  display: "swap",
  variable: "--font-interface",
});

export default async function Layout({ children }: { children: ReactNode }) {
  const locale = (await cookies()).get("pi_locale")?.value === "es" ? "es" : "en";
  return (
    <html lang={locale}>
      <body className={dmSans.variable}><LocaleProvider initialLocale={locale}>{children}</LocaleProvider></body>
    </html>
  );
}
