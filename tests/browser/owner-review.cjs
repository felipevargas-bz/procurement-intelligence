const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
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
    const headers = (version) => ({
      Origin: origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID(),
      ...(version ? { "If-Match": version } : {}),
    });
    const send = (path, data, version) => context.request.post(origin + path, { headers: headers(version), data });
    const title = `Quote review ${randomUUID().slice(0, 8)}`;
    const initial = await send("/api/cases", { title, description: "", comparison_currency: "USD" });
    assert.equal(initial.status(), 201);
    const { id: caseId } = await initial.json();
    const root = `/api/cases/${caseId}`;
    const definition = {
      fields: [{ key: "memory_gb", label: "Memory", type: "integer", report_if_missing: true },
               { key: "warranty", label: "Warranty", type: "integer", report_if_missing: true }],
      rules: [], preferences: [], reason: "Synthetic review test",
    };
    assert.equal((await send(root + "/requirements", definition, '"1"')).status(), 201);
    async function form(label) {
      const result = await send(root + "/sources/form", { label, fields: { memory_gb: 32 }, note: "" });
      assert.equal(result.status(), 201);
      return result.json();
    }
    const initialDraft = await form("Reviewable form");
    const rejectedDraft = await form("Rejected form");
    const staleDraft = await form("Stale requirement form");
    const open = async (source, label) => {
      await page.goto(origin + `/?case=${caseId}&source=${source}`);
      await page.getByRole("heading", { name: label, exact: true }).waitFor();
      await page.getByRole("region", { name: "Proposal review" }).waitFor();
    };
    await open(rejectedDraft.source_id, "Rejected form");
    await page.getByText("Other review actions", { exact: true }).click();
    await page.getByLabel("Reason to discard draft").fill("Synthetic duplicate for review");
    await page.getByRole("button", { name: "Discard extraction draft" }).click();
    await page.getByRole("status").filter({ hasText: "Extraction draft discarded." }).first().waitFor();
    assert.equal(await page.getByRole("button", { name: "Data correct, next" }).count(), 0);

    await open(initialDraft.source_id, "Reviewable form");
    const invalid = await send(`/api/proposals/${initialDraft.proposal_id}/confirm`, {
      reviewed_evidence_ids: [], acknowledged_findings: [],
      changes: { memory_gb: "invalid grouped value" }, reason: "Synthetic rejected correction",
    }, '"1"');
    assert.equal(invalid.status(), 422);
    const untouched = await (await context.request.get(origin + `/api/proposals/${initialDraft.proposal_id}`)).json();
    assert.equal(untouched.revision, 1);
    assert.equal(untouched.definition.facts[0].value, 32);
    await page.getByRole("button", { name: "Correct data" }).click();
    await page.getByRole("region", { name: "Proposal review" }).getByLabel("Memory").fill("48");
    await page.getByLabel("Why did you correct these data?").fill("Owner checked configuration");
    const submitted = page.waitForResponse((response) =>
      response.url().endsWith(`/proposals/${initialDraft.proposal_id}/confirm`));
    await page.getByRole("button", { name: "Save review and continue" }).click();
    const confirmed = await submitted;
    assert.equal(confirmed.status(), 201);
    const record = await confirmed.json();
    const old = await send(`/api/proposals/${initialDraft.proposal_id}/confirm`, {
      reviewed_evidence_ids: [], acknowledged_findings: [],
    }, '"1"');
    assert.equal(old.status(), 412);
    const quotation = await (await context.request.get(origin + `/api/quotes/${record.id}`)).json();
    assert.equal(quotation.definition.facts[0].value, 48);
    assert.equal(quotation.definition.facts[0].owner_assertion.previous_value, 32);
    assert.equal(quotation.definition.facts[1].status, "UNKNOWN");
    assert.equal(quotation.definition.facts[1].value, null);

    const update = await send(root + "/requirements", { ...definition, reason: "New case revision" }, '"2"');
    assert.equal(update.status(), 201);
    const stale = await send(`/api/proposals/${staleDraft.proposal_id}/confirm`, {
      reviewed_evidence_ids: [], acknowledged_findings: [],
    }, '"1"');
    assert.equal(stale.status(), 412);

    const assistant = await send(root + "/assistant", {
      action: "ASK", message: "Can you organize the stated memory?", source_ids: [initialDraft.source_id],
    });
    assert.equal(assistant.status(), 202);
    const accepted = await assistant.json();
    for (let tries = 0; tries < 20; tries++) {
      const run = await (await context.request.get(origin + `/api/runs/${accepted.run_id}`)).json();
      if (run.state === "FAILED") {
        assert.equal(run.error.code, "AI_NOT_CONFIGURED");
        const messages = await (await context.request.get(origin + root + "/assistant")).json();
        assert(messages.items.some((item) => item.role === "OWNER"));
        assert(!messages.items.some((item) => item.role === "ASSISTANT"));
        console.log("Grouped correction, invalid-change rollback, rejection, stale review and truthful unavailable assistant passed.");
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
    throw new Error("The unavailable provider did not report a failed run.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
