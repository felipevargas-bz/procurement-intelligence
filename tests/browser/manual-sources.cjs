const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID, createHash } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const origin = input.origin;
    await page.goto(origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();
    const session = await (await context.request.get(origin + "/api/auth/session")).json();
    const headers = (key = randomUUID(), version) => ({
      Origin: origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": key,
      ...(version ? { "If-Match": version } : {}),
    });
    const title = `Source capture ${randomUUID().slice(0, 8)}`;
    async function newCase(title) {
      const result = await context.request.post(origin + "/api/cases", {
        headers: headers(), data: { title, description: "", comparison_currency: "USD" },
      });
      assert.equal(result.status(), 201);
      return (await result.json()).id;
    }
    const caseId = await newCase(title);
    const foreign = await newCase(title + " other");
    const root = origin + `/api/cases/${caseId}`;
    const requirements = await context.request.post(root + "/requirements", {
      headers: headers(randomUUID(), '"1"'),
      data: { fields: [{ key: "memory_gb", type: "integer", label: "Memory", report_if_missing: true }],
        rules: [], preferences: [], reason: "Synthetic field definition" },
    });
    assert.equal(requirements.status(), 201);
    await page.goto(origin + `/?case=${caseId}#case-sources`);
    await page.getByRole("heading", { name: title, exact: true }).waitFor();
    const content = "Cotización ñ 👋\n<script>window.embeddedMarkupRan = true</script>";
    await page.getByLabel("Paste one or more quotations").fill(content);

    const submission = page.waitForResponse((response) => response.url() === root + "/sources/text");
    await page.getByRole("button", { name: "Add quotations", exact: true }).click();
    const receipt = await submission;
    assert.equal(receipt.status(), 202);
    const result = await receipt.json();
    const source = origin + `/api/sources/${result.resource_id}`;
    await page.getByRole("button", { name: "Review details", exact: true }).click();
    await page.locator("pre.source-text").waitFor();
    assert.equal(await page.locator("pre.source-text").textContent(), content);
    assert.equal(await page.evaluate(() => window.embeddedMarkupRan), undefined);
    const snapshot = await (await context.request.get(source)).json();
    assert.equal(snapshot.label, "Cotización ñ 👋");
    assert.equal(snapshot.revision.scan_state, "NOT_APPLICABLE");
    assert.equal(snapshot.revision.content_hash, createHash("sha256").update(content).digest("hex"));

    const corrected = { input_kind: "MANUAL_TEXT", text: "Quote revised:\nCorrected source", reason: "Clarified spelling" };
    const wrong = await context.request.post(origin + `/api/cases/${foreign}/sources/${result.resource_id}/revisions`, {
      headers: headers(randomUUID(), '"1"'), data: corrected,
    });
    assert.equal(wrong.status(), 404);
    const change = await context.request.post(root + `/sources/${result.resource_id}/revisions`, {
      headers: headers(randomUUID(), '"1"'), data: corrected,
    });
    assert.equal(change.status(), 202);
    const old = await (await context.request.get(source + "?revision=1")).json();
    assert.equal(old.text, content);
    const revised = await (await context.request.get(source)).json();
    assert.equal(revised.revision.reason, "Clarified spelling");
    assert.equal(revised.revision.number, 2);
    assert.equal(revised.text, corrected.text);

    const key = randomUUID();
    const payload = { label: "Synthetic form", fields: { memory_gb: 32 }, note: "Owner provided" };
    const form = await context.request.post(root + "/sources/form", { headers: headers(key), data: payload });
    assert.equal(form.status(), 201);
    const draft = await form.json();
    assert.equal(draft.state, "WAITING_REVIEW");
    const identical = await context.request.post(root + "/sources/form", { headers: headers(key), data: payload });
    assert.deepEqual(await identical.json(), draft);
    const oversized = await context.request.post(root + "/sources/text", {
      headers: headers(), data: { label: "Oversized Unicode test", input_kind: "MANUAL_TEXT", text: "ñ".repeat(131073) },
    });
    assert.equal(oversized.status(), 413);

    let state;
    for (let tries = 0; tries < 20; tries++) {
      const run = await (await context.request.get(origin + result.status_url)).json();
      state = run.state;
      if (state === "FAILED") break;
      assert(["QUEUED", "RUNNING"].includes(state), `unexpected state ${state}`);
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
    assert.equal(state, "FAILED");
    assert.equal((await (await context.request.get(source + "?revision=1")).json()).proposals.length, 0);
    const timeline = await (await context.request.get(origin + `/api/runs/${result.run_id}/events?after_sequence=0`)).json();
    assert(timeline.items.some((event) => event.stage === "SCAN" && event.event === "STAGE_NOT_APPLICABLE"));
    console.log("Unicode capture, safe rendering, prior revision, cross-case denial, form replay, limits and truthful extraction failure passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
