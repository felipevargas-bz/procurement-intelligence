const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: input.mobile ? 390 : 1440, height: 860 }, acceptDownloads: true });
    await page.goto(input.origin);
    if (input.bilingual) {
      await page.getByLabel("Language").selectOption("es");
      await page.getByRole("heading", { name: "Iniciar sesión" }).waitFor();
      await page.reload();
      assert.equal(await page.locator("html").getAttribute("lang"), "es");
      assert.equal(await page.getByLabel("Idioma").inputValue(), "es");
    }
    await page.getByLabel(input.bilingual ? "Usuario" : "Username").focus();
    await page.keyboard.type(input.username);
    await page.keyboard.press("Tab");
    assert(await page.getByLabel(input.bilingual ? "Contraseña" : "Password", { exact: true }).evaluate((field) => field === document.activeElement));
    await page.keyboard.type(input.password);
    await page.keyboard.press("Enter");
    await page.getByRole("heading", { name: input.bilingual ? "Espacio de compras" : "Owner workspace" }).waitFor();

    async function capture(name) {
      if (input.captureDir) await page.screenshot({ path: `${input.captureDir}/after-${name}-${input.mobile ? "mobile" : "desktop"}.png`, fullPage: true });
    }
    await capture("intake");
    const title = "Generator quotations · Browser verification";
    const description = page.getByLabel(input.bilingual ? "Describe tu compra" : "Describe your purchase");
    assert.equal(await description.inputValue(), "");
    await page.getByRole("button", { name: input.bilingual ? "Usar este ejemplo" : "Use this example" }).press("Enter");
    const purchase = await description.inputValue();
    assert.match(purchase, /1[.,]200 kW COP/);
    assert(await description.evaluate((element) => element === document.activeElement));
    await page.getByRole("button", { name: input.bilingual ? "Ingresar requisitos manualmente" : "Enter requirements manually" }).click();
    const capacityInput = page.getByLabel(input.bilingual ? "Capacidad mínima" : "Minimum capacity");
    const titleInput = page.getByLabel(input.bilingual ? "Título de la comparación" : "Comparison title");
    const create = page.getByRole("button", { name: input.bilingual ? "Confirmar prioridades" : "Confirm priorities" });
    assert.equal(await titleInput.inputValue(), input.bilingual ? "Comparación de cotizaciones de generadores" : "Generator quotation comparison");
    assert.equal(await capacityInput.inputValue(), "1200");
    if (input.bilingual) {
      await capacityInput.fill("12.34");
      await create.click();
      await page.getByText(/Ingresa una capacidad válida/).waitFor();
      assert.equal(await capacityInput.getAttribute("aria-invalid"), "true");
      assert(await capacityInput.evaluate((element) => element === document.activeElement));
      assert.equal(await page.getByLabel("Lo que necesitas").inputValue(), purchase);
      await capacityInput.fill("1.200");
    }
    await capture("setup");
    await titleInput.fill(title);
    if (input.bilingual) {
      await page.getByLabel("Idioma").selectOption("en");
      assert.equal(await page.getByLabel("Comparison title").inputValue(), title);
      assert.equal(await page.getByLabel("Minimum capacity").inputValue(), "1.200");
    }
    await page.getByLabel("Condition wording").fill("At least 1,200 kW COP");
    const confirmation = page.waitForResponse((response) => response.url().endsWith("/confirm") &&
      response.request().method() === "POST");
    await page.getByRole("button", { name: "Confirm priorities" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Save priorities and continue" }).click();
    const created = await (await confirmation).json();
    assert.equal(created.requirements.rules.length, 1);
    assert.equal(created.requirements.rules[0].value, "1200");
    assert.equal(created.description, purchase);
    await page.getByRole("heading", { name: title }).waitFor();
    await capture("add");

    async function confirm() {
      const review = page.getByRole("region", { name: "Proposal review" });
      const confirmed = page.waitForResponse((response) => response.url().endsWith("/confirm") &&
        response.request().method() === "POST" && response.status() === 201);
      await review.getByRole("button", { name: /Data correct, next|Save review and/ }).click();
      await confirmed;
    }

    async function uploadReference(label, filename) {
      await page.getByRole("button", { name: "Add quotes", exact: true }).click();
      const spanish = input.bilingual && label === "A";
      if (spanish) await page.getByLabel("Language").selectOption("es");
      await page.getByRole("button", { name: spanish ? "Cargar archivo" : "Upload file", exact: true }).click();
      await page.locator('input[type="file"]')
        .setInputFiles({ name: filename, mimeType: "application/pdf", buffer: readFileSync(`fixtures/files/${filename}`) });
      await page.getByRole("button", { name: spanish ? "Añadir cotización" : "Add quotation" }).click();
      await page.getByRole("heading", { name: "Quotation A", exact: true }).waitFor({ timeout: 120000 });
      await page.getByRole("button", { name: "Quotation A", exact: true }).click();
      if (input.mobile) await page.getByRole("button", { name: "Original", exact: true }).click();
      await page.getByRole("img", { name: spanish ? "Página 1 de Quotation A" : "Page 1 of Quotation A" }).waitFor();
      if (label === "A") await capture("evidence");
      if (input.mobile) await page.getByRole("button", { name: spanish ? "Datos" : "Facts", exact: true }).click();
      if (spanish) {
        await page.getByRole("region", { name: "Revisión de propuesta" }).waitFor();
        await page.getByLabel("Idioma").selectOption("en");
      }
      const review = page.getByRole("region", { name: "Proposal review" });
      await review.getByRole("button", { name: "Correct data" }).click();
      const capacity = review.getByRole("group", { name: "Rated capacity", exact: true });
      await capacity.getByLabel("Capacity value").fill("1200");
      await capacity.getByLabel("Operating rating").selectOption("COP");
      await review.getByRole("group", { name: "Quotation price" }).getByLabel("Amount").fill("185000");
      await review.getByLabel("Delivery (days)", { exact: true }).fill("21");
      await review.getByLabel("Warranty (months)", { exact: true }).fill("12");
      await review.getByLabel("Why did you correct these data?").fill("Owner reviewed the synthetic PDF quotation.");
      await confirm();
      if (label === "A") await capture("review");
    }
    await uploadReference("A", "offer-a.pdf");
    await uploadReference("A2", "offer-a-copy.pdf");

    for (const [label, amount, unit, basis, price, currency, delivery, warranty] of [
      ["B", "1500", "kVA", "PRP", "160000", "USD", "14", ""],
      ["C", "1250", "kW", "COP", "170000", "EUR", "35", ""],
    ]) {
      await page.getByRole("button", { name: "Add quotes", exact: true }).click();
      await page.getByRole("button", { name: "Enter manually", exact: true }).click();
      await page.getByLabel("Quotation name").fill(label);
      const capacity = page.getByRole("group", { name: "Rated capacity", exact: true });
      await capacity.getByLabel("Capacity value").fill(amount);
      await capacity.getByLabel("Unit").selectOption(unit);
      await capacity.getByLabel("Operating rating").selectOption(basis);
      const money = page.getByRole("group", { name: "Quotation price", exact: true });
      await money.getByLabel("Amount").fill(price);
      await money.getByLabel("Currency").selectOption(currency);
      await page.getByLabel("Delivery (days)", { exact: true }).fill(delivery);
      await page.getByLabel("Warranty (months)", { exact: true }).fill(warranty);
      await page.getByRole("button", { name: "Add quotation" }).click();
      await page.getByRole("heading", { name: label, exact: true }).waitFor();
      await page.getByRole("button", { name: label, exact: true }).click();
      await confirm();
    }

    await page.getByRole("button", { name: "Review details", exact: true }).click();
    if (input.mobile) {
      const response = await page.request.get(`${input.origin}/api/cases/${created.id}/quotation-reviews`);
      const original = (await response.json()).items.find((offer) => offer.label === "Quotation A");
      await page.locator("#review-quotation-choice").selectOption(original.id);
    } else {
      await page.locator(".review-tabs").getByRole("button", { name: /Quotation A/ }).first().click();
    }
    await page.getByText("Sources and processing", { exact: true }).click();
    await page.getByRole("heading", { name: "Possible duplicate: Quotation A" }).waitFor();
    await page.getByRole("button", { name: "Mark as duplicate of Quotation A", exact: true }).click();
    await page.getByText("Quotation duplicates", { exact: true }).click();
    await page.getByText(/Quotation A \/ Quotation A · CONFIRM/).waitFor();

    await page.getByRole("button", { name: "Compare and report", exact: true }).click();
    await page.getByText("Change rate", { exact: true }).click();
    await page.getByLabel("Rate", { exact: true }).fill("1.10");
    await page.locator("#rate-note").fill("Fictional supplied rate");
    await page.getByRole("button", { name: "Save rate snapshot" }).click();
    await page.getByText("Reference date not supplied", { exact: true }).waitFor();
    await page.getByText("Change rate", { exact: true }).click();

    await page.getByRole("button", { name: "Compare quotations" }).click();
    const results = page.getByRole("region", { name: "Quotation results" });
    await results.getByText("USD 187,000.00", { exact: true }).waitFor();
    assert.match(await results.getByRole("row", { name: /^B / }).innerText(), /Needs clarification/);
    await results.getByText("Confirmed duplicate · excluded", { exact: true }).waitFor();

    await capture("compare");
    if (input.mobile) {
      await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
      await capture("compare-dark");
      await page.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
    }
    for (const width of [1440, 1024, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 860 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `page overflow at ${width}px`);
    }
    await page.setViewportSize({ width: input.mobile ? 390 : 1440, height: 860 });
    await page.getByRole("button", { name: "View report", exact: true }).press("Enter");
    assert(await page.locator("#comparison-report-title").evaluate((element) => element === document.activeElement));
    await page.getByText("Draft report · Revision 1").waitFor();
    let finalRevision = 2;
    if (input.editQuestions) {
      await page.getByText("Supplier clarification drafts", { exact: true }).click();
      const question = "Please confirm capacity in kW under a COP rating for this synthetic test.";
      await page.getByLabel("Question 1 for B").fill(question);
      await page.getByRole("button", { name: "Back to comparison", exact: true }).click();
      const row = results.getByRole("row").filter({ hasText: /Meets requirements.*1,200/s }).first();
      await row.locator("summary").click();
      await row.getByRole("button", { name: "View evidence for Quotation A", exact: true }).click();
      await page.getByRole("img", { name: "Page 1 of Quotation A" }).waitFor();
      await page.getByRole("button", { name: "Compare and report", exact: true }).click();
      await page.getByRole("button", { name: "View report", exact: true }).click();
      assert.equal(await page.getByLabel("Question 1 for B").inputValue(), question);
      assert(new URL(page.url()).searchParams.get("rate"));
      await page.getByRole("button", { name: "Save draft questions" }).click();
      await page.getByText("Draft report · Revision 2").waitFor();
      finalRevision = 3;
    }
    const count = await page.getByLabel("Saved comparison").locator("option").count();
    for (const item of await page.locator('input[name="findings"]').all()) await item.check();
    await page.getByRole("button", { name: "Save report version" }).dblclick();
    await page.getByText(`Finalized report · Revision ${finalRevision}`).waitFor();
    await capture("report");
    const download = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download JSON" }).click();
    const output = JSON.parse(readFileSync(await (await download).path(), "utf8"));
    const markdownDownload = page.waitForEvent("download");
    await page.getByRole("link", { name: "Download Markdown" }).click();
    const markdown = readFileSync(await (await markdownDownload).path(), "utf8").replaceAll("\\", "");
    assert.match(markdown, /187000\.00/);
    assert.match(markdown, /1\.10 USD/);
    assert.match(markdown, /1,200 kW COP/);
    assert.match(markdown, /Drafts remain unsent/);
    if (input.editQuestions) assert.match(markdown, /Please confirm capacity in kW under a COP rating for this synthetic test/);
    if (input.capture) await page.screenshot({ path: input.capture, fullPage: true });
    assert.equal(output.content.result.unique_quote_count, 3);
    assert.equal(output.content.supplier_question_drafts.find((entry) => entry.quotation === "B").status, "UNSENT");

    if (input.bilingual) {
      await page.getByLabel("Language").selectOption("es");
      await page.getByText(`Informe finalizado · Versión ${finalRevision}`).waitFor();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.locator(".report-results").getByText("Requiere aclaración", { exact: true }).waitFor();
      const spanishFile = page.waitForEvent("download");
      await page.getByRole("link", { name: "Descargar Markdown" }).click();
      const spanish = readFileSync(await (await spanishFile).path(), "utf8").replaceAll("\\", "");
      assert.match(spanish, /^## Comparación$/m);
      assert.match(spanish, /Los borradores están pendientes de envío/);
      assert.match(spanish, /Confirme el dato «Garantía»/);
      assert.match(spanish, /1\.10 USD/);
      if (input.editQuestions) assert.match(spanish, /Please confirm capacity in kW under a COP rating for this synthetic test/);
      const spanishJson = page.waitForEvent("download");
      await page.getByRole("link", { name: "Descargar JSON" }).click();
      assert.deepEqual(JSON.parse(readFileSync(await (await spanishJson).path(), "utf8")), output);
      await page.reload();
      await page.getByRole("heading", { name: title }).waitFor();
      assert.equal(await page.locator("html").getAttribute("lang"), "es");
      await page.getByLabel("Idioma").selectOption("en");
    }
    await page.setViewportSize({ width: 390, height: 760 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.reload();
    await page.getByRole("heading", { name: title }).waitFor();
    await page.getByRole("link", { name: "Download Markdown" }).waitFor();
    const inputs = page.locator("details.comparison-inputs");
    if (!(await inputs.evaluate((element) => element.open))) await inputs.locator("summary").click();
    await page.getByLabel("Saved comparison").waitFor();
    assert.equal(await page.getByLabel("Saved comparison").locator("option").count(), count);
    assert(await page.getByLabel("Saved comparison").inputValue());
    console.log("Keyboard login, browser-only A/A2/B/C reference flow, responsive layout and repeat protection passed.");
    if (input.bilingual) console.log("Spanish login, setup and PDF review, in-progress language switch, persisted preference, Spanish Markdown and identical JSON passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
