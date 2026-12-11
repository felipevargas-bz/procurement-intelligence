import { readFile } from "node:fs/promises";

export const runtime = "nodejs";

const requests = new Map([
  ["GET /auth/session", 0],
  ["POST /auth/login", 8192],
  ["POST /auth/logout", 1024],
  ["POST /auth/activity", 1024],
  ["GET /system/status", 0],
  ["GET /cases", 0],
  ["GET /setups", 0],
  ["POST /setups", 64 * 1024],
  ["POST /cases", 32 * 1024],
]);
const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const setup = new RegExp(`^/setups/${uuid}$`);
const setupAction = new RegExp(`^/setups/${uuid}/(?:prepare|confirm)$`);
const caseRecord = new RegExp(`^/cases/${uuid}$`);
const requirementRecord = new RegExp(`^/cases/${uuid}/requirements/[1-9][0-9]{0,8}$`);
const runRead = new RegExp(`^/runs/${uuid}(?:/events)?$`);
const runWrite = new RegExp(`^/runs/${uuid}/(?:retry|cancel|rescan)$`);
const caseSources = new RegExp(`^/cases/${uuid}/sources$`);
const membersSource = new RegExp(`^/cases/${uuid}/sources/(?:text|form|${uuid}/(?:revisions|paste-actions))$`);
const fileUpload = new RegExp(`^/cases/${uuid}/sources/upload$`);
const sourceRecord = new RegExp(`^/sources/${uuid}(?:/pages/[1-9][0-9]?)?$`);
const caseRates = new RegExp(`^/cases/${uuid}/fx-snapshots$`);
const analysisReport = new RegExp(`^/analyses/${uuid}/reports$`);
const reportRecord = new RegExp(`^/reports/${uuid}$`);
const reportRead = new RegExp(`^/reports/${uuid}(?:/export)?$`);
const reportWrite = new RegExp(`^/(?:analyses/${uuid}/reports|reports/${uuid}/finalize)$`);
const analysesRoute = new RegExp(`^/cases/${uuid}/analyses$`);
const analysisRead = new RegExp(`^/analyses/${uuid}$`);
const rateRead = new RegExp(`^/fx-snapshots/${uuid}$`);
const decisionRoute = new RegExp(`^/cases/${uuid}/duplicate-decisions$`);
const caseReviews = new RegExp(`^/cases/${uuid}/quotation-reviews$`);
const caseQuotes = new RegExp(`^/cases/${uuid}/quotes$`);
const caseAssistant = new RegExp(`^/cases/${uuid}/assistant$`);
const reviewRead = new RegExp(`^/(?:proposals|quotes)/${uuid}$`);
const reviewWrite = new RegExp(`^/(?:proposals/${uuid}/(?:revisions|confirm|reject)|quotes/${uuid}/revisions)$`);
const requirements = new RegExp(`^/cases/${uuid}/requirements$`);

function routeLimit(method: string, path: string) {
  if (method === "GET" && analysisReport.test(path)) return 0;
  if (method === "PATCH" && reportRecord.test(path)) return 512 * 1024;
  if (method === "GET" && setup.test(path)) return 0;
  if (method === "PATCH" && setup.test(path) || method === "POST" && setupAction.test(path)) return 64 * 1024;
  if (method === "GET" && (caseRecord.test(path) || requirementRecord.test(path) || runRead.test(path) || caseSources.test(path) || sourceRecord.test(path) || caseAssistant.test(path) || reviewRead.test(path) || decisionRoute.test(path) || caseQuotes.test(path) || caseReviews.test(path) || caseRates.test(path) || rateRead.test(path) || analysesRoute.test(path) || analysisRead.test(path) || reportRead.test(path))) return 0;
  if (method === "POST" && (caseAssistant.test(path) || reviewWrite.test(path) || decisionRoute.test(path) || caseRates.test(path) || analysesRoute.test(path) || reportWrite.test(path))) return 1024 * 1024;
  if (method === "POST" && runWrite.test(path)) return 1024;
  if (method === "POST" && fileUpload.test(path)) return 4 * 1024 * 1024;
  if (method === "POST" && membersSource.test(path)) return 1024 * 1024;
  if (method === "PATCH" && caseRecord.test(path)) return 32 * 1024;
  if (method === "POST" && requirements.test(path)) return 1024 * 1024;
  return requests.get(`${method} ${path}`);
}

function approvedQuery(method: string, path: string, query: URLSearchParams) {
  if (method === "POST" && fileUpload.test(path)) {
    return query.size === 0 || (query.size === 1 && ["en", "es"].includes(query.get("language") ?? ""));
  }
  if (method === "GET" && reportRead.test(path) && path.endsWith("/export")) {
    if (query.size === 0) return true;
    const format = query.get("format");
    if (query.size === 1) return format === "json" || format === "markdown";
    return query.size === 2 && format === "markdown" && ["en", "es"].includes(query.get("lang") ?? "");
  }
  if (method === "GET" && runRead.test(path) && path.endsWith("/events")) {
    return query.size === 0 || (query.size === 1 && /^\d{1,19}$/.test(query.get("after_sequence") ?? ""));
  }
  if (method === "GET" && sourceRecord.test(path)) {
    for (const [key, value] of query) {
      if (query.getAll(key).length !== 1) return false;
      if (key === "case_id" && new RegExp(`^${uuid}$`).test(value)) continue;
      if (["offset", "revision"].includes(key) && /^\d{1,10}$/.test(value)) continue;
      return false;
    }
    return true;
  }
  if (method !== "GET" || (path !== "/cases" && !caseSources.test(path) && !caseQuotes.test(path) && !caseReviews.test(path) && !caseRates.test(path))) return query.size === 0;
  for (const [key, value] of query) {
    if (query.getAll(key).length !== 1) return false;
    if (key === "limit" && /^[1-9][0-9]{0,2}$/.test(value)) continue;
    if (key === "cursor" && new RegExp(`^${uuid}$`).test(value)) continue;
    return false;
  }
  return true;
}

const RESPONSE_LIMIT = 4 * 1024 * 1024;
const forwarded = ["origin", "content-type", "x-csrf-token", "if-match", "idempotency-key"];
const returned = ["content-type", "x-request-id", "retry-after", "etag", "content-disposition"];

class LimitError extends Error {}

async function bounded(stream: ReadableStream<Uint8Array> | null, limit: number) {
  if (!stream) return undefined;
  const reader = stream.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      size += chunk.value.length;
      if (size > limit) {
        void reader.cancel().catch(() => {});
        throw new LimitError();
      }
      chunks.push(chunk.value);
    }
  } finally {
    reader.releaseLock();
  }
  return Buffer.concat(chunks, size);
}

function fail(status: number, detail: string) {
  return Response.json({ status, detail }, { status, headers: { "Cache-Control": "no-store" } });
}

function approvedCookies(https: boolean) {
  const names = https ? ["__Host-pi_session", "__Host-pi_preauth"] : ["pi_session_dev", "pi_preauth_dev"];
  return new Set(names);
}

function requestCookies(cookie: string, names: Set<string>) {
  const selected = new Map<string, string>();
  for (const fragment of cookie.split(";")) {
    const match = /^([^=]+)=([A-Za-z0-9_-]{43})$/.exec(fragment.trim());
    if (match && names.has(match[1])) {
      if (selected.has(match[1])) return "";
      selected.set(match[1], match[2]);
    }
  }
  return [...selected].map(([name, value]) => `${name}=${value}`).join("; ");
}

function approvedSetCookie(header: string, names: Set<string>, https: boolean) {
  const [value, ...attrs] = header.split(";");
  const match = /^([^=]+)=(?:[A-Za-z0-9_-]{43}|"")$/.exec(value);
  if (!match || !names.has(match[1])) return false;
  const flags = new Set<string>();
  for (const attr of attrs) {
    const [name, ...values] = attr.trim().toLowerCase().split("=");
    const attrValue = values.join("=");
    if (flags.has(name)) return false;
    flags.add(name);
    if (name === "httponly" && !attrValue) continue;
    if (name === "secure" && https && !attrValue) continue;
    if (name === "path" && attrValue === "/") continue;
    if (name === "samesite" && attrValue === "lax") continue;
    if (name === "max-age" && /^(0|600|28800)$/.test(attrValue)) continue;
    if (name === "expires" && Number.isFinite(Date.parse(attrValue))) continue;
    return false;
  }
  return flags.has("httponly") && flags.has("path") && flags.has("samesite") &&
    flags.has("max-age") && (!https || flags.has("secure"));
}

function configuredOrigin(value: string, allowHttp: boolean) {
  const url = new URL(value);
  if (url.origin !== value || (url.protocol !== "https:" && !(allowHttp && url.protocol === "http:"))) {
    throw new Error("Invalid configured origin");
  }
  return url;
}

async function proxy(request: Request) {
  const requested = new URL(request.url);
  const path = requested.pathname.slice(4);
  const limit = routeLimit(request.method, path);
  if (limit === undefined || requested.pathname.includes("%") ||
      !approvedQuery(request.method, path, requested.searchParams)) {
    return fail(404, "Route unavailable");
  }

  let application: URL;
  let upstream: URL;
  let key: string;
  try {
    application = configuredOrigin(process.env.APP_ORIGIN ?? "", true);
    const local = application.protocol === "http:";
    if (local && !["localhost", "127.0.0.1", "[::1]"].includes(application.hostname)) {
      throw new Error("Local application origin must use loopback");
    }
    upstream = configuredOrigin(process.env.BACKEND_ORIGIN ?? "", local);
    key = process.env.BACKEND_PROXY_KEY_FILE
      ? (await readFile(process.env.BACKEND_PROXY_KEY_FILE, "utf8")).replace(/\r?\n$/, "")
      : process.env.BACKEND_PROXY_KEY ?? "";
    if (!/^[!-~]{32,4096}$/.test(key)) throw new Error("Invalid proxy credential");
  } catch {
    return fail(503, "Application connection is unconfigured");
  }

  if (request.headers.get("host")?.toLowerCase() !== application.host) {
    return fail(421, "Host is not allowed");
  }

  const length = request.headers.get("content-length");
  if (length !== null && (!/^\d{1,8}$/.test(length) || Number(length) > limit)) {
    return fail(413, "Request too large");
  }

  let body;
  try {
    body = await bounded(request.body, limit);
  } catch (error) {
    return error instanceof LimitError ? fail(413, "Request too large") : fail(400, "Invalid request body");
  }

  if (fileUpload.test(path)) {
    try {
      const contentType = request.headers.get("content-type") ?? "";
      if (!contentType.toLowerCase().startsWith("multipart/form-data;")) return fail(415, "Expected a multipart upload");
      const fields = await new Response(body, { headers: { "Content-Type": contentType } }).formData();
      const file = fields.get("file");
      const labels = fields.getAll("label");
      if (fields.getAll("file").length !== 1 || !(file instanceof File) || labels.length > 1 ||
          labels.some((label) => typeof label !== "string") ||
          [...fields.keys()].some((key) => key !== "file" && key !== "label")) {
        return fail(400, "Submit one file with at most one label");
      }
      if (file.size > 3 * 1024 * 1024) return fail(413, "The file exceeds 3 MiB");
    } catch {
      return fail(400, "Invalid multipart upload");
    }
  }

  const https = application.protocol === "https:";
  const names = approvedCookies(https);
  const headers = new Headers({ "X-Backend-Proxy-Key": key });
  for (const name of forwarded) {
    const value = request.headers.get(name);
    if (value !== null) {
      if (value.length > 512) return fail(400, "Invalid request headers");
      headers.set(name, value);
    }
  }

  const cookie = request.headers.get("cookie") ?? "";
  if (cookie.length > 4096) return fail(400, "Invalid request headers");
  const selected = requestCookies(cookie, names);
  if (selected) headers.set("cookie", selected);

  try {
    const target = new URL(`/v1${path}`, upstream);
    target.search = requested.searchParams.toString();
    const result = await fetch(target, {
      method: request.method, headers, body, cache: "no-store",
      redirect: "manual", signal: AbortSignal.timeout(10_000),
    });
    if (result.status >= 300 && result.status < 400) {
      void result.body?.cancel().catch(() => {});
      return fail(502, "Unexpected backend response");
    }
    const responseHeaders = new Headers({ "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
    for (const name of returned) {
      const value = result.headers.get(name);
      if (value) responseHeaders.set(name, value);
    }
    for (const value of result.headers.getSetCookie()) {
      if (!approvedSetCookie(value, names, https)) {
        void result.body?.cancel().catch(() => {});
        return fail(502, "Unexpected backend cookie");
      }
      responseHeaders.append("Set-Cookie", value);
    }
    const preview = path.includes("/pages/");
    if (preview && result.ok && result.headers.get("content-type") !== "image/jpeg") {
      void result.body?.cancel().catch(() => {});
      return fail(502, "Unexpected page content");
    }
    if (preview) responseHeaders.set("Content-Security-Policy", "default-src 'none'; sandbox");
    const responseBody = await bounded(result.body, preview ? 2 * 1024 * 1024 : RESPONSE_LIMIT);
    return new Response(responseBody, { status: result.status, headers: responseHeaders });
  } catch {
    return fail(502, "Backend unavailable");
  }
}

export { proxy as GET, proxy as POST, proxy as PATCH };
