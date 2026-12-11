const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  assert(input.freeTierConfirmed === true || input.billableAuthorized === true, "Authorize live inference before running this test");
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await page.goto(input.origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    let caseId = input.resumeCaseId;
    if (caseId) {
      assert.match(caseId, /^[a-f0-9-]{36}$/);
      await page.getByRole("link", { name: "New comparison" }).waitFor();
      await page.goto(`${input.origin}/?case=${caseId}#case-sources`);
      await page.getByRole("heading", { name: "Add quotations" }).waitFor();
    } else {
      await page.getByRole("link", { name: "New comparison" }).click();
      let setup;
      if (input.resumeSetupRun) {
        const saved = (await (await page.request.get(`${input.origin}/api/setups`)).json()).draft;
        assert.equal(saved.active_run, input.resumeSetupRun);
        setup = saved;
        await page.getByRole("button", { name: "Continue saved setup" }).click();
      } else {
        await page.getByLabel("Describe your purchase").fill(
          "A generator with at least 1,200 kW COP. Prefer lower price and earlier delivery. Collect warranty information.",
        );
        const accepted = page.waitForResponse((response) => response.url().endsWith("/api/setups") &&
          response.request().method() === "POST");
        await page.getByRole("button", { name: "Prepare requirements with AI" }).click();
        const response = await accepted;
        assert.equal(response.status(), 201);
        setup = await response.json();
      }
      console.log(`Gemini setup run: ${setup.active_run}`);
      const dialog = page.getByRole("dialog", { name: "What matters most for this purchase?" });
      const intake = page.getByRole("heading", { name: "Add quotations" });
      await dialog.or(intake).waitFor({ timeout: 120000 });
      if (await dialog.isVisible()) await dialog.getByRole("button", { name: "Save priorities and continue" }).click();
      await intake.waitFor();
      await page.getByText("Minimum capacity: 1,200 kW COP").waitFor();
      const saved = await (await page.request.get(`${input.origin}/api/setups/${setup.id}`)).json();
      caseId = new URL(page.url()).searchParams.get("case");
      assert.equal(caseId, saved.case_id);
      const created = await (await page.request.get(`${input.origin}/api/cases/${caseId}`)).json();
      const { fields, rules, preferences, number } = created.requirements;
      assert.equal(number, 1);
      assert.equal(rules.length, 1);
      assert.equal(rules[0].value, "1200");
      assert.equal(rules[0].unit, "kW");
      assert.equal(rules[0].rating, "COP");
      assert(preferences.some((item) => item.field === "normalized_price" && item.direction === "MINIMIZE"));
      assert(preferences.some((item) => item.direction === "MINIMIZE" &&
        fields.some((field) => field.key === item.field && /delivery/i.test(field.label))));
    }

    await page.getByRole("button", { name: "Paste text", exact: true }).click();
    await page.getByLabel("Paste one or more quotations").fill(readFileSync("fixtures/sources/generators-a.txt", "utf8"));
    const textAccepted = page.waitForResponse((response) => response.url().endsWith("/sources/text") &&
      response.request().method() === "POST");
    await page.getByRole("button", { name: "Add quotations", exact: true }).click();
    const textResponse = await textAccepted;
    assert.equal(textResponse.status(), 202);
    const { run_id: textRun } = await textResponse.json();
    console.log(`Gemini quotation text run: ${textRun}`);
    await page.getByRole("button", { name: "Quotation A", exact: true }).click({ timeout: 120000 });
    const review = page.getByRole("region", { name: "Proposal review" });
    const extraction = await (await page.request.get(`${input.origin}/api/runs/${textRun}`)).json();
    assert(["COMPLETE", "PARTIAL"].includes(extraction.extraction_status), `Quotation extraction: ${extraction.extraction_status}`);
    await review.getByText("1,200 kW COP", { exact: true }).waitFor();
    await review.getByText("USD 185,000", { exact: false }).waitFor();
    await review.getByText("21 days", { exact: false }).waitFor();
    await review.getByText("12 months", { exact: false }).waitFor();
    await review.getByRole("button", { name: /in the original/ }).first().waitFor();
    const run = await (await page.request.get(`${input.origin}/api/runs/${textRun}`)).json();
    assert(["COMPLETE", "PARTIAL"].includes(run.extraction_status));
    const reviewSaved = page.waitForResponse((response) => response.url().endsWith("/confirm") &&
      response.request().method() === "POST" && response.status() === 201);
    await review.getByRole("button", { name: /Data correct, next|Save review and see comparison/ }).click();
    await reviewSaved;

    console.log(`Setup and grounded quotation text extraction passed for case ${caseId}.`);
    if (!input.checkVision) return;

    await page.getByRole("button", { name: "Add quotes", exact: true }).click();
    await page.getByRole("button", { name: "Upload file", exact: true }).click();
    await page.locator('input[type="file"]').setInputFiles("fixtures/files/offer-c-scan.pdf");
    await page.getByRole("button", { name: "Add quotation" }).click();
    const recorded = page.waitForResponse((response) => /\/api\/proposals\/[^/?]+$/.test(response.url()) &&
      response.request().method() === "GET");
    await page.locator(".quote-queue button").first().click({ timeout: 180000 });
    const definition = (await (await recorded).json()).definition;
    await page.getByRole("button", { name: "Original", exact: true }).click();
    await page.getByRole("img", { name: /^Page 1 of / }).waitFor();
    assert(definition.coverage.pages.some((item) => item.extraction === "OCR" && item.state === "EXTRACTED"));
    assert(definition.evidence.some((item) => item.kind === "PAGE_REGION" && item.page === 1));
    assert(definition.facts.some((fact) => fact.value?.amount === "1250" && fact.value?.rating === "COP"));
    console.log(`Live synthetic setup, text extraction and scan vision evidence passed for case ${caseId}.`);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
