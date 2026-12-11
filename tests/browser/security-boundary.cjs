const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const origin = input.origin;
    const resources = [];
    page.on("response", (response) => {
      if (response.url().includes("/_next/static/") && response.url().endsWith(".js")) resources.push(response);
    });
    const initial = await page.goto(origin);
    assert.match(initial.headers()["content-security-policy"], /nonce-/);
    await page.getByRole("heading", { name: "Owner sign-in" }).waitFor();
    const before = await context.request.get(origin + "/api/auth/session", { headers: {
      "X-Backend-Proxy-Key": "client cannot select a private credential",
      "X-Forwarded-For": "203.0.113.100",
      "X-Forwarded-Host": "unrelated.example",
    } });
    assert.equal(before.status(), 200);
    assert.equal(before.headers()["cache-control"], "no-store");
    const preauth = await before.json();
    const headers = { Origin: origin, "X-CSRF-Token": preauth.csrf_token };
    const extra = await context.request.post(origin + "/api/auth/login", { headers, data: {
      username: input.username, password: input.password, is_owner: true,
    } });
    assert.equal(extra.status(), 422);
    assert(!((await extra.text()).includes(input.password)));

    const logged = await context.request.post(origin + "/api/auth/login", { headers, data: {
      username: input.username, password: input.password,
    } });
    assert.equal(logged.status(), 200);
    const session = await logged.json();
    assert(!Object.keys(session).some((key) => /bearer|session_token|cookie/.test(key)));
    const active = (await context.cookies()).find((cookie) => cookie.name === "pi_session_dev");
    assert(active?.httpOnly);
    assert(!(await logged.text()).includes(active.value));

    const denied = await context.request.post(origin + "/api/cases", {
      headers: { Origin: origin, "X-CSRF-Token": "wrong" },
      data: { title: "Forged case", description: "", comparison_currency: "USD" },
    });
    assert.equal(denied.status(), 403);
    const status = await context.request.get(origin + "/api/system/status");
    assert.equal(status.status(), 200);
    assert.equal(status.headers()["cache-control"], "no-store");
    const visible = await status.json();
    assert.equal(visible.database, "Available");
    assert(visible.provider && visible.worker && visible.scanner && visible.storage);
    assert(!JSON.stringify(visible).includes(input.password));

    for (const path of ["/api/http%3A%2F%2Funrelated.example", "/api/%2e%2e/health/ready", "/api/auth/session?upstream=https://unrelated.example"]) {
      assert.equal((await context.request.get(origin + path)).status(), 404);
    }
    assert(resources.length > 0);
    for (const response of resources) {
      const text = await response.text();
      assert(!text.includes("BACKEND_PROXY_KEY"));
      assert(!text.includes("AI_KEY_FILE"));
      assert(!text.includes("/run/secrets/"));
      assert(!text.includes(active.value));
    }
    console.log("Browser proxy, Origin/CSRF, no-store, token placement, safe status and static bundle checks passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
