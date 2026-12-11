const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const context = await browser.newContext({ acceptDownloads: true });
    const page = await context.newPage();
    const origin = input.origin;
    await page.goto(origin + `/?case=${input.case_id}`);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();
    await page.getByRole("button", { name: "Compare and report", exact: true }).click();
    await page.getByRole("region", { name: "Quotation results" }).waitFor();
    const inputs = page.locator(".comparison-inputs");
    if (!await inputs.evaluate((element) => element.open)) await inputs.locator("summary").click();
    const selected = page.waitForResponse((response) => response.url().endsWith(`/analyses/${input.analysis_id}`));
    await page.getByLabel("Saved comparison").selectOption(input.analysis_id);
    await selected;
    await page.getByRole("button", { name: "View report", exact: true }).click();
    await page.getByText("Draft report · Revision 1").waitFor();
    await page.getByText("Supplier clarification drafts", { exact: true }).click();
    await page.getByText("Please provide the rated capacity in kW at the COP operating rating.").waitFor();
    await page.getByText(/Please confirm Warranty months/).first().waitFor();
    const acknowledgements = page.locator('form input[name="findings"]');
    for (const item of await acknowledgements.all()) await item.check();
    await page.getByText("Add an optional note", { exact: true }).click();
    await page.getByLabel("Owner note (optional)", { exact: true }).fill("<script>window.reportExecuted = true</script> Synthetic reviewed record");

    const confirmation = page.waitForResponse((response) => response.url().endsWith("/finalize"));
    await page.getByRole("button", { name: "Save report version" }).click();
    const reply = await confirmation;
    assert.equal(reply.status(), 200);
    const final = await reply.json();
    await page.getByText("Finalized report · Revision 2").waitFor();
    const download = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download JSON" }).click();
    const path = await (await download).path();
    const json = JSON.parse(readFileSync(path, "utf8"));
    assert.equal(json.content.result_hash, final.content.result_hash);
    assert.equal(json.content.inputs.fx_snapshot.rate, "1.10");
    assert.equal(json.content.result.unique_quote_count, 3);
    assert.equal(json.content.supplier_question_drafts.find((draft) => draft.quotation === "B").status, "UNSENT");

    const md = await context.request.get(origin + `/api/reports/${final.id}/export?format=markdown`);
    assert.equal(md.status(), 200);
    assert.match(md.headers()["content-disposition"], /^attachment; filename="report-/);
    const content = await md.text();
    assert(!content.includes("<script>"));
    assert(content.includes("&lt;script&gt;"));

    const session = await (await context.request.get(origin + "/api/auth/session")).json();
    const headers = { Origin: origin, "X-CSRF-Token": session.csrf_token };
    const stale = await context.request.post(origin + `/api/reports/${final.id}/finalize`, {
      headers: { ...headers, "If-Match": '"1"' }, data: { acknowledged_findings: [], owner_note: "Overwriting attempt" },
    });
    assert.equal(stale.status(), 412);
    const draftAi = await context.request.post(origin + `/api/cases/${input.case_id}/assistant`, {
      headers, data: { action: "DRAFT_QUESTIONS", message: "Draft grounded questions", source_ids: [], analysis_id: input.analysis_id },
    });
    assert.equal(draftAi.status(), 202);
    for (let tries = 0; tries < 30; tries++) {
      const request = await draftAi.json();
      const run = await (await context.request.get(origin + request.status_url)).json();
      if (run.state === "SUCCEEDED") break;
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    const exported = await (await context.request.get(origin + `/api/reports/${final.id}/export?format=json`)).json();
    assert.deepEqual(exported, json);
    console.log("Owner finalized the reference report, downloaded immutable safe exports and retained grounded unsent drafts.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
