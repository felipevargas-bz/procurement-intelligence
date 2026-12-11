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
    await page.goto(origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();
    const title = `FX source selection ${Date.now()}`;
    await page.getByLabel("Describe your purchase").fill(title);
    await page.getByRole("button", { name: "Enter requirements manually" }).click();
    await page.getByLabel("Comparison title").fill(title);
    await page.getByRole("button", { name: "Confirm priorities" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Save priorities and continue" }).click();
    await page.getByRole("heading", { name: title }).waitFor();
    await page.getByRole("button", { name: "Compare and report", exact: true }).click();
    await page.getByText("Change", { exact: true }).click();
    await page.getByLabel("Rate", { exact: true }).fill("1.10");
    await page.getByLabel("Source note").fill("Fictional supplied reference rate");
    const pending = page.waitForResponse((response) => response.url().endsWith("/fx-snapshots") &&
      response.request().method() === "POST");
    await page.getByRole("button", { name: "Save rate snapshot" }).click();
    const receipt = await pending;
    assert.equal(receipt.status(), 201);
    const provided = await receipt.json();
    assert.equal(provided.rate, "1.10");
    assert.equal(provided.effective_date, null);
    await page.locator("#comparison-exchange-rates summary").getByText(/Reference date not supplied/).waitFor();
    await page.getByText("Fictional supplied reference rate", { exact: true }).waitFor();

    const caseId = new URL(page.url()).searchParams.get("case");
    const path = origin + `/api/cases/${caseId}/fx-snapshots`;
    const session = await (await context.request.get(origin + "/api/auth/session")).json();
    const headers = { Origin: origin, "X-CSRF-Token": session.csrf_token };
    const denied = await context.request.post(path, { headers, data: {
      mode: "EXTERNAL", provider: "ECB", base_currency: "EUR", quote_currency: "COP",
    } });
    assert.equal(denied.status(), 422);
    const manual = await context.request.post(path, { headers, data: {
      mode: "MANUAL", base_currency: "USD", quote_currency: "COP", rate: "4100.25",
      effective_date: "2025-12-08", source_note: "Synthetic operator-entered rate",
    } });
    assert.equal(manual.status(), 201);
    assert.equal((await manual.json()).effective_date, "2025-12-08");
    const later = await (await context.request.get(origin + `/api/fx-snapshots/${provided.id}`)).json();
    assert.equal(later.rate, "1.10");
    assert.equal(later.effective_date, null);

    console.log("Provided and manual snapshots, selection, unsupported external COP and immutable history passed.");
    if (input.live_fx) {
      const fetch = await context.request.post(path, { headers, data: {
        mode: "EXTERNAL", provider: "ECB", base_currency: "EUR", quote_currency: "USD",
      } });
      assert.equal(fetch.status(), 202);
      const accepted = await fetch.json();
      for (let i = 0; i < 55; i++) {
        const run = await (await context.request.get(origin + accepted.status_url)).json();
        if (run.state === "SUCCEEDED") {
          const rate = await (await context.request.get(origin + `/api/fx-snapshots/${run.result_ref}`)).json();
          assert(rate.response_hash?.length === 64);
          assert.equal(rate.mode, "EXTERNAL");
          console.log(`Live ECB verification passed: publication ${rate.effective_date}; EUR/USD ${rate.rate}.`);
          return;
        }
        if (run.state === "FAILED") throw new Error(run.error?.detail ?? "Live ECB job failed");
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      throw new Error("Live ECB job did not finish");
    }
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
