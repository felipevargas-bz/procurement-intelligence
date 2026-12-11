"use client";

import { LanguageSelector, useLocale } from "./i18n";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { SystemStatus } from "./system-status";
import { Cases } from "./cases";
import { forgetPurchaseSetup } from "./setup";

interface Session {
  authenticated: boolean;
  csrf_token: string;
  owner?: { id: string; username: string };
  expires_at?: string;
}

async function loadSession(): Promise<Session> {
  const result = await fetch("/api/auth/session", { cache: "no-store" });
  if (!result.ok) throw new Error("Owner access is temporarily unavailable.");
  return result.json();
}

function post(path: string, csrf: string, data: unknown) {
  return fetch(`/api/auth/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify(data),
  });
}

function Brand() {
  return <div className="brand">
    <span className="brand-mark" aria-hidden="true"><i /><i /><i /></span>
    <span>Procurement Intelligence</span>
  </div>;
}

export function OwnerAccess() {
  const { t } = useLocale();
  const [session, setSession] = useState<Session>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reveal, setReveal] = useState(false);
  const lastInteraction = useRef(0);

  useEffect(() => {
    let active = true;
    loadSession().then(
      (value) => { if (active) setSession(value); },
      (failure: Error) => { if (active) setError(failure.message); },
    );
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!session?.authenticated) return;
    lastInteraction.current = Date.now();
    let checking = false;
    async function checkSession() {
      if (checking) return;
      checking = true;
      try {
        const refreshed = await loadSession();
        setSession((current) => current === session ? refreshed : current);
        if (!refreshed.authenticated) setError("Your session ended. Sign in to continue.");
      } catch {
        // Keep the workspace mounted when the session cannot be checked.
      } finally {
        checking = false;
      }
    }
    const onActivity = (event: Event) => {
      if (!event.isTrusted || Date.now() - lastInteraction.current < 60_000) return;
      lastInteraction.current = Date.now();
      void post("activity", session.csrf_token, {}).then(async (result) => {
        if (result.status === 401) {
          await checkSession();
        }
      }).catch(() => {});
    };
    window.addEventListener("owner-session-check", checkSession);
    window.addEventListener("pointerdown", onActivity);
    window.addEventListener("keydown", onActivity);
    return () => {
      window.removeEventListener("owner-session-check", checkSession);
      window.removeEventListener("pointerdown", onActivity);
      window.removeEventListener("keydown", onActivity);
    };
  }, [session]);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session || busy) return;
    setBusy(true);
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      const response = await post("login", session.csrf_token, {
        username: form.get("username"),
        password: form.get("password"),
      });
      if (response.ok) setSession(await response.json());
      else if (response.status === 401) setError("Invalid username or password.");
      else if (response.status === 429) setError("Too many attempts. Try again later.");
      else if (response.status === 403) {
        setSession(await loadSession());
        setError("The sign-in form expired. Try again.");
      } else setError("Owner access is temporarily unavailable.");
    } catch {
      setError("Owner access is temporarily unavailable.");
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    if (!session || busy) return;
    setBusy(true);
    setError("");
    try {
      const response = await post("logout", session.csrf_token, {});
      if (response.ok || response.status === 401) {
        forgetPurchaseSetup();
        setSession(undefined);
        setSession(await loadSession());
      } else setError("Sign-out failed. Try again.");
    } catch {
      setError("Owner access is temporarily unavailable.");
    } finally {
      setBusy(false);
    }
  }

  if (session?.authenticated) return <>
    <header className="app-header">
      <div className="app-header-inner">
        <Brand />
        <div className="account-actions">
          <LanguageSelector />
          <SystemStatus />
          <span className="account-name">{session.owner?.username}</span>
          <button className="quiet-button" disabled={busy} onClick={logout}>{t("Sign out")}</button>
        </div>
      </div>
    </header>
    <main id="main-content">
      {error && <p role="alert" className="shell-alert">{t(error)}</p>}
      <Cases csrf={session.csrf_token} />
    </main>
  </>;

  return <main className="sign-in-layout">
    <section className="sign-in-intro" aria-label="Procurement Intelligence">
      <Brand />
      <div className="sign-in-story">
        <h2>{t("Compare quotes with evidence.")}</h2>
        <p>{t("Set your requirements, review source documents, and build a comparison you can trace back to the original quotes.")}</p>
        <ol className="sign-in-journey">
          <li>{t("Set requirements")}</li>
          <li>{t("Review sources")}</li>
          <li>{t("Compare and report")}</li>
        </ol>
      </div>
    </section>
    <section className="sign-in-panel" aria-labelledby="sign-in-title">
      <div className="sign-in-content">
        <LanguageSelector />
        <h1 id="sign-in-title">{session ? t("Owner sign-in") : t("Owner access")}</h1>
        {session && <p>{t("Sign in to open your procurement workspace.")}</p>}
        {error && <p role="alert">{t(error)}</p>}
        {!session && !error && <p role="status">{t("Checking owner session…")}</p>}
        {session && <form action="/api/auth/login" method="post" onSubmit={login} aria-busy={busy}>
          <label htmlFor="username">{t("Username")}</label>
          <input id="username" name="username" autoComplete="username" maxLength={64} required />
          <label htmlFor="password">{t("Password")}</label>
          <input id="password" name="password" type={reveal ? "text" : "password"} autoComplete="current-password" required />
          <label className="check-label"><input type="checkbox" checked={reveal} onChange={(event) => setReveal(event.target.checked)} /> {t("Show password")}</label>
          <button disabled={busy}>{busy ? t("Signing in…") : t("Sign in")}</button>
        </form>}
      </div>
    </section>
  </main>;
}
