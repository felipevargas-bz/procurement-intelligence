export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init?: RequestInit, allowNull = false): Promise<T> {
  const response = await fetch(path, { cache: "no-store", ...init });
  const value = await response.json().catch(() => undefined);
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event("owner-session-check"));
    throw new ApiError(response.status, typeof value?.detail === "string" ? value.detail : "Request failed.");
  }
  if (value === undefined || (value === null && !allowNull)) throw new Error("Request failed.");
  return value;
}

export function write(csrf: string, method: "POST" | "PATCH", data: unknown, version?: number) {
  const headers = new Headers({
    "Content-Type": "application/json",
    "X-CSRF-Token": csrf,
    "Idempotency-Key": crypto.randomUUID(),
  });
  if (version !== undefined) headers.set("If-Match", `"${version}"`);
  return { method, headers, body: JSON.stringify(data) };
}

