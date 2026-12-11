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
    const open = async (item) => {
      const address = new URL(origin);
      address.searchParams.set("case", item.case_id);
      address.searchParams.set("source", item.id);
      await page.goto(address.href);
      await page.getByRole("heading", { name: item.label, exact: true }).waitFor();
    };
    await page.goto(origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();

    await open(input.review);
    await page.getByRole("status").filter({ hasText: "Ready for manual review" }).waitFor();
    const image = page.getByRole("img", { name: `Page 1 of ${input.review.label}` });
    await image.waitFor();
    const imageUrl = await image.getAttribute("src");
    const preview = await context.request.get(origin + imageUrl);
    assert.equal(preview.status(), 200);
    assert.equal(preview.headers()["content-type"], "image/jpeg");
    assert.equal(preview.headers()["x-content-type-options"], "nosniff");
    assert.equal((await preview.body())[0], 0xff);
    assert.match(await page.locator("pre.source-text").textContent(), /COP/);
    await page.reload();
    await page.getByRole("heading", { name: input.review.label, exact: true }).waitFor();

    await open(input.failed);
    await page.getByRole("status").filter({ hasText: "Processing failed" }).waitFor();
    await page.getByText(/Provide an unencrypted copy of the PDF/).waitFor();
    assert.equal(await page.locator("img.page-preview").count(), 0);

    await open(input.quarantine);
    await page.getByRole("status").filter({ hasText: "Quarantined" }).waitFor();
    await page.getByText(/The antivirus scanner quarantined this file/).waitFor();
    assert.equal((await context.request.get(origin + `/api/sources/${input.quarantine.id}/pages/1`)).status(), 404);

    await page.getByRole("button", { name: "Add quotes", exact: true }).click();
    await page.getByRole("button", { name: "Paste text", exact: true }).click();
    const literal = "Subject: Queued document test\n<script>window.runFromSource = true</script> Synthetic review";
    await page.getByLabel("Source text").fill(literal);
    await page.getByRole("button", { name: "Add quotation" }).click();
    await page.getByRole("heading", { name: "Queued document test", exact: true }).waitFor();
    await page.getByRole("status").filter({ hasText: "Queued" }).waitFor();
    assert.equal(await page.locator("pre.source-text").textContent(), literal);
    assert.equal(await page.evaluate(() => window.runFromSource), undefined);
    await page.getByRole("button", { name: "Cancel processing" }).click();
    await page.getByRole("status").filter({ hasText: "Cancelled" }).waitFor();
    console.log("Real previews, reload context, failed and quarantined statuses, queued review and cancellation passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
