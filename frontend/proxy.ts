import { type NextRequest, NextResponse } from "next/server";

export default function proxy(request: NextRequest) {
  let origin: URL;
  try {
    origin = new URL(process.env.APP_ORIGIN ?? "");
  } catch {
    return new NextResponse("Application origin is unconfigured", { status: 503 });
  }
  if (request.headers.get("host")?.toLowerCase() !== origin.host) {
    return new NextResponse("Host is not allowed", { status: 421 });
  }

  const nonce = btoa(crypto.randomUUID());
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`,
    "style-src 'self'",
    "img-src 'self' data:",
    "object-src 'none'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "form-action 'self'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Referrer-Policy", "no-referrer");
  if (origin.protocol === "https:") {
    response.headers.set("Strict-Transport-Security", "max-age=31536000");
  }
  return response;
}
