const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({
    executablePath: process.env.PROCUREMENT_BROWSER,
    headless: true,
  });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const origin = input.origin;
    await page.goto(origin);
    await page.getByRole("heading", { name: "Owner sign-in" }).waitFor();
    const preauth = (await context.cookies()).find((item) => item.name === "pi_preauth_dev");
    assert(preauth?.httpOnly);
    assert.equal((await context.request.get(origin + "/api/system/status")).status(), 401);

    const anonymous = await (await context.request.get(origin + "/api/auth/session")).json();
    const forged = await context.request.post(origin + "/api/auth/login", {
      headers: { Origin: "https://unrelated.example", "X-CSRF-Token": anonymous.csrf_token },
      data: { username: input.username, password: input.password },
    });
    assert.equal(forged.status(), 403);

    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();

    const cookies = await context.cookies();
    const active = cookies.find((item) => item.name === "pi_session_dev");
    assert(active?.httpOnly);
    assert.equal(active.sameSite, "Lax");
    assert.equal(active.path, "/");
    assert.notEqual(active.value, preauth.value);
    assert(!cookies.some((item) => item.name === "pi_preauth_dev"));
    assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);

    await page.reload();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();
    assert.equal((await context.request.get(origin + "/api/system/status")).status(), 200);
    const missingCsrf = await context.request.post(origin + "/api/auth/logout", {
      headers: { Origin: origin },
      data: {},
    });
    assert.equal(missingCsrf.status(), 403);

    await page.getByRole("button", { name: "Sign out" }).click();
    await page.getByRole("heading", { name: "Owner sign-in" }).waitFor();
    assert(!((await context.cookies()).some((item) => item.name === "pi_session_dev")));
    const replay = await browser.newContext();
    await replay.addCookies([active]);
    assert.equal((await replay.request.get(origin + "/api/system/status")).status(), 401);
    await replay.close();

    const hostRejected = await context.request.get(origin, { headers: { Host: "unrelated.example" } });
    assert.equal(hostRejected.status(), 421);
    const unknown = await context.request.get(origin + "/api/health/ready");
    assert.equal(unknown.status(), 404);
    console.log("Browser sign-in, refresh, host, Origin, CSRF, logout and replay assertions passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
