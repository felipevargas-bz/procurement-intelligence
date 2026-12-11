const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const credentials = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage();
    await page.goto(credentials.origin);
    await page.getByLabel("Username").fill(credentials.username);
    await page.getByLabel("Password", { exact: true }).fill(credentials.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();
    const title = `Quotation naming verification ${Date.now()}`;
    const session = await (await page.request.get(credentials.origin + "/api/auth/session")).json();
    const created = await page.request.post(credentials.origin + "/api/cases", {
      headers: { Origin: credentials.origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID() },
      data: { title, description: "Synthetic upload and pasted text verification", comparison_currency: "USD" },
    });
    assert.equal(created.status(), 201);
    const record = await created.json();
    await page.goto(credentials.origin + `/?case=${record.id}#case-sources`);
    await page.getByRole("heading", { name: title, exact: true }).waitFor();
    await page.getByRole("button", { name: "Upload file", exact: true }).click();
    assert.equal(await page.getByLabel("Quotation name").count(), 0);

    for (const [buffer, expected] of [
      [Buffer.alloc(3 * 1024 * 1024 + 1, 97), 413],
      [readFileSync("fixtures/files/offer-a.pdf"), 202],
    ]) {
      await page.getByLabel("File (PDF, TXT, PNG or JPEG, up to 3 MiB)", { exact: true })
        .setInputFiles({ name: "browser-fixture.pdf", mimeType: "application/pdf", buffer });
      const pending = page.waitForResponse((response) => response.url().endsWith("/sources/upload"));
      await page.getByRole("button", { name: "Add quotation" }).click();
      assert.equal((await pending).status(), expected);
    }
    await page.getByRole("heading", { name: "Quotation A", exact: true }).waitFor({ timeout: 120000 });
    await page.getByRole("button", { name: /^Quotation A/ }).waitFor();

    await page.locator('input[type="file"]').setInputFiles({
      name: "malformed.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\nMalformed synthetic file.\n%%EOF\n"),
    });
    const invalid = page.waitForResponse((response) => response.url().endsWith("/sources/upload") &&
      response.request().method() === "POST");
    await page.getByRole("button", { name: "Add quotation" }).click();
    const accepted = await invalid;
    assert.equal(accepted.status(), 202);
    const receipt = await accepted.json();
    await page.getByRole("status").filter({ hasText: "Processing failed" }).waitFor();
    await page.getByText(/The file could not be decoded/).waitFor();
    const run = await (await page.request.get(`${credentials.origin}/api/runs/${receipt.run_id}`)).json();
    assert.equal(run.stage, "PARSE_OCR");
    assert.equal(run.error.code, "PARSE_INVALID_DOCUMENT");
    await page.getByRole("button", { name: "Paste text", exact: true }).click();
    assert.equal(await page.getByLabel("Quotation name").count(), 0);
    await page.getByLabel("Source text").fill("Asunto: Recovery text\nOriginal source retained. Alternative quotation entered separately.");
    await page.getByRole("button", { name: "Add quotation" }).click();
    await page.getByRole("heading", { name: "Recovery text", exact: true }).waitFor();
    if (credentials.verifyAiName) {
      await page.getByLabel("Source text").fill(
        "Buenos días, Andrea. En Motores Brisa del Norte SAS podemos suministrar el generador que solicitaron. " +
        "El valor es USD 185000 y la entrega tarda 21 días. Quedo atento a tus comentarios.",
      );
      const pasted = page.waitForResponse((response) => response.url().endsWith("/sources/text") &&
        response.request().method() === "POST");
      await page.getByRole("button", { name: "Add quotation" }).click();
      const aiSource = await (await pasted).json();
      console.log(`Gemini naming run: ${aiSource.run_id}`);
      await page.getByRole("heading", { name: "Motores Brisa del Norte SAS", exact: true }).waitFor({ timeout: 75000 });
      const saved = await (await page.request.get(`${credentials.origin}/api/sources/${aiSource.resource_id}?case_id=${record.id}`)).json();
      assert.equal(saved.label, "Motores Brisa del Norte SAS");
      console.log("Gemini named a pasted email from its body without a Subject line.");
    }
    console.log("Browser naming from PDF content and pasted email subject, upload size enforcement and parser failure recovery passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
