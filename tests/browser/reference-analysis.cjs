const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const reference = JSON.parse(readFileSync("fixtures/reference-case.json", "utf8"));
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
    const post = async (path, data, version, status) => {
      const reply = await context.request.post(origin + path, {
        headers: { Origin: origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID(),
          ...(version ? { "If-Match": version } : {}) }, data,
      });
      const value = await reply.json();
      assert.equal(reply.status(), status, JSON.stringify(value));
      return value;
    };
    const get = async (path) => {
      const reply = await context.request.get(origin + path);
      assert.equal(reply.status(), 200);
      return reply.json();
    };

    const title = `Deterministic reference ${Date.now()}`;
    const item = await post("/api/cases", { title, description: "", comparison_currency: "USD" }, null, 201);
    const root = `/api/cases/${item.id}`;
    const rules = JSON.parse(readFileSync(reference.rules_path, "utf8"));
    const requirements = await post(root + "/requirements", { ...rules, reason: "Reference requirements" }, '"1"', 201);
    const quotes = {};
    for (const fixture of reference.quotes) {
      const definition = JSON.parse(readFileSync(fixture.proposal_path, "utf8"));
      const fields = Object.fromEntries(definition.facts.map((fact) => [fact.field, fact.value]));
      const source = await post(root + "/sources/form", { label: definition.quotation_label, fields }, null, 201);
      const quote = await post(`/api/proposals/${source.proposal_id}/confirm`, {
        reviewed_evidence_ids: [], acknowledged_findings: [],
      }, '"1"', 201);
      quotes[fixture.id] = quote.revision_id;
    }
    const duplicate = await post(root + "/duplicate-decisions", {
      quote_revision_id: quotes["quote-a2"], canonical_quote_revision_id: quotes["quote-a"],
      reason: reference.duplicate_decisions[0].reason, decision: "CONFIRM",
    }, '"2"', 201);
    const rate = await post(root + "/fx-snapshots", {
      mode: "PROVIDED", base_currency: "EUR", quote_currency: "USD", rate: "1.10",
      effective_date: null, source_note: "Reference supplied rate",
    }, null, 201);

    async function comparison(snapshot) {
      const queued = await post(root + "/analyses", {
        quote_revision_ids: Object.values(quotes), requirements_revision_id: requirements.id,
        fx_snapshot_id: snapshot, duplicate_decision_ids: [duplicate.id],
      }, null, 202);
      for (let cycle = 0; cycle < 30; cycle++) {
        const current = await get(`/api/analyses/${queued.resource_id}`);
        if (current.state === "SUCCEEDED") return current;
        assert(["QUEUED", "RUNNING"].includes(current.state), JSON.stringify(current));
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
      throw new Error("Comparison did not complete");
    }

    const first = await comparison(rate.id);
    const rows = Object.fromEntries(first.result.rows.map((row) => [row.quote_revision_id, row]));
    for (const [key, value] of Object.entries(reference.expected.rule_results)) {
      assert.equal(rows[quotes[key]].rules[0].status, value);
    }
    for (const [key, value] of Object.entries(reference.expected.normalized_prices)) {
      assert.equal(rows[quotes[key]].normalized_price.amount, value);
    }
    assert.equal(rows[quotes["quote-a2"]].compliance, "DUPLICATE");
    assert.equal(first.result.unique_quote_count, 3);
    assert.deepEqual(first.result.ranking, [quotes["quote-a"], quotes["quote-c"]]);
    assert.equal(first.result.preliminary_candidate, quotes["quote-a"]);
    assert.deepEqual(first.result.commercial_differences[0].deltas_from_candidate,
      { normalized_price: "2000.00", delivery_days: "14" });

    const replacement = await post(root + "/fx-snapshots", {
      mode: "MANUAL", base_currency: "EUR", quote_currency: "USD", rate: "1.0855",
      effective_date: "2025-12-08", source_note: "Synthetic rate change for history test",
    }, null, 201);
    const second = await comparison(replacement.id);
    assert.notEqual(first.input_hash, second.input_hash);
    assert.equal(second.result.rows.find((row) => row.quote_revision_id === quotes["quote-c"]).normalized_price.amount,
      "184535.00");
    assert.equal(second.result.preliminary_candidate, quotes["quote-c"]);
    assert.deepEqual(second.result.commercial_differences[0].deltas_from_candidate,
      { normalized_price: "465.00", delivery_days: "-14" });
    assert.deepEqual((await get(`/api/analyses/${first.id}`)).result, first.result);

    await page.goto(origin + `/?case=${item.id}`);
    await page.getByRole("heading", { name: title }).waitFor();
    await page.getByRole("button", { name: "Compare and report", exact: true }).click();
    await page.getByRole("region", { name: "Quotation results" }).waitFor();
    const inputs = page.locator(".comparison-inputs");
    if (!await inputs.evaluate((element) => element.open)) await inputs.locator("summary").click();
    await page.getByLabel("Saved comparison").selectOption(first.id);
    await page.getByRole("region", { name: "Quotation results" }).waitFor();
    await page.getByText(/Preliminary recommendation: A/).waitFor();
    await page.getByText("USD 187,000.00", { exact: true }).waitFor();
    await page.getByText("Duplicate of quotation A", { exact: true }).waitFor();
    await page.getByText(/costs USD 2,000 less and arrives 14 days earlier/).waitFor();
    await page.getByLabel("Saved comparison").selectOption(second.id);
    await page.getByText(/costs USD 465 less, but the other quotation arrives 14 days earlier/).waitFor();
    console.log(`Fixture case ${item.id}; USD rate ${rate.id}`);
    console.log("Reference case, frozen rate revisions, unchanged prior analysis and comparison screen passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
