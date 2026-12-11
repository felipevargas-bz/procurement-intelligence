const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const { origin, username, password } = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage();
    const root = origin + "/api";
    const anonymous = await (await page.request.get(root + "/auth/session")).json();
    assert.equal((await page.request.post(root + "/auth/login", {
      data: { username, password }, headers: { Origin: origin, "X-CSRF-Token": anonymous.csrf_token },
    })).status(), 200);
    const session = await (await page.request.get(root + "/auth/session")).json();
    await page.context().addCookies([{ name: "pi_locale", value: "es", url: origin }]);

    async function get(path) {
      const response = await page.request.get(root + path);
      assert.equal(response.status(), 200, path);
      return response.json();
    }

    async function create(path, data, version) {
      const response = await page.request.post(root + path, {
        data, headers: { Origin: origin, "X-CSRF-Token": session.csrf_token,
          "Idempotency-Key": randomUUID(), ...(version ? { "If-Match": `"${version}"` } : {}) },
      });
      assert.equal(response.status(), 201, path);
      return response.json();
    }

    const item = await create("/cases", {
      title: "Manual exchange rate fixture", description: "", comparison_currency: "USD",
    });
    const casePath = "/cases/" + item.id;
    await create(casePath + "/requirements", {
      fields: [{ key: "price", label: "Quotation price", type: "money", report_if_missing: true }],
      rules: [{ id: "price-stated", label: "Price stated", field: "price", operator: "exists", mandatory: true }],
      preferences: [{ field: "normalized_price", direction: "MINIMIZE" }], reason: "Manual exchange-rate fixture",
    }, item.version);
    const source = await create(casePath + "/sources/form", {
      label: "Euro supplier", fields: { price: { amount: "170000", currency: "EUR" } },
    });
    await create(`/proposals/${source.proposal_id}/confirm`, { reviewed_evidence_ids: [], acknowledged_findings: [] }, 1);

    await page.goto(`${origin}/?case=${item.id}#case-comparison`);
    const editor = page.locator("#comparison-exchange-rates");
    const rate = editor.getByLabel("Tasa", { exact: true });
    const date = editor.getByLabel("Fecha de vigencia", { exact: true });
    const note = editor.getByLabel("Nota de la fuente", { exact: true });
    const save = editor.getByRole("button", { name: "Guardar tasa de cambio" });
    const select = editor.locator("#chosen-rate");
    const submit = page.getByRole("button", { name: "Comparar cotizaciones", exact: true });
    const table = page.getByRole("region", { name: "Resultados de las cotizaciones" });
    const snapshotPath = casePath + "/fx-snapshots";
    const effectiveDate = "2025-12-08";
    const sourceNote = "Controlled recorded rate";

    await editor.locator("summary").click();
    await editor.locator("#rate-mode").selectOption("MANUAL");
    await date.fill(effectiveDate);
    await note.fill(sourceNote);

    let writes = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith(snapshotPath)) writes++;
    });
    const cases = [
      ["", /hasta ocho decimales/], ["-1,0855", /mayor que cero/], ["0", /mayor que cero/],
      ["0,000000001", /hasta ocho decimales/], ["1.234,5678", /sin separadores de miles/],
      ["1,085", /dos maneras/], ["1.085", /dos maneras/], ["1e2", /hasta ocho decimales/],
      ["123456789012345678,1", /18 cifras significativas/],
    ];
    for (const [input, explanation] of cases) {
      await rate.fill(input);
      await save.click();
      const alert = editor.getByRole("alert").filter({ hasText: explanation });
      await alert.waitFor();
      assert.equal(await rate.inputValue(), input);
      assert.equal(await rate.getAttribute("aria-invalid"), "true");
      assert.equal(await rate.getAttribute("aria-describedby"), await alert.getAttribute("id"));
      assert(await rate.evaluate((input) => input === document.activeElement));
    }
    assert.equal(writes, 0);
    assert.deepEqual((await get(snapshotPath)).items, []);

    function postResponse(path) {
      return page.waitForResponse((response) => response.url().endsWith(path) && response.request().method() === "POST");
    }
    await rate.fill("1,0855");
    await editor.locator("#rate-quote").selectOption("EUR");
    const rejected = postResponse(snapshotPath);
    await save.click();
    assert.equal((await rejected).status(), 422);
    await editor.getByRole("alert").getByText(/Revisa las monedas, la fecha de vigencia y la nota de la fuente/).waitFor();
    assert.equal(await rate.inputValue(), "1,0855");
    assert.equal(await date.inputValue(), effectiveDate);
    assert.equal(await note.inputValue(), sourceNote);
    assert.doesNotMatch(await editor.innerText(), /Value error|Enter a positive decimal rate/);
    await editor.locator("#rate-quote").selectOption("USD");

    async function saveRate(input, canonical) {
      await rate.fill(input);
      const saved = postResponse(snapshotPath);
      await save.click();
      const response = await saved;
      assert.equal(response.status(), 201);
      assert.equal(response.request().postDataJSON().rate, canonical);
      const snapshot = await response.json();
      assert.equal(snapshot.rate, canonical);
      assert.equal(snapshot.mode, "MANUAL");
      assert.equal(snapshot.effective_date, effectiveDate);
      assert.equal(snapshot.source_note, sourceNote);
      await select.locator(`option[value="${snapshot.id}"]`).waitFor({ state: "attached" });
      return snapshot;
    }

    async function compare(snapshot) {
      assert.equal(await select.inputValue(), snapshot.id);
      const created = postResponse(casePath + "/analyses");
      await submit.click();
      const response = await created;
      assert.equal(response.status(), 202);
      const { resource_id: id } = await response.json();
      for (let cycle = 0; cycle < 40; cycle++) {
        const analysis = await get("/analyses/" + id);
        if (analysis.state === "SUCCEEDED") {
          assert.equal(analysis.fx_snapshot.id, snapshot.id);
          assert.equal(analysis.result.rows[0].normalized_price.amount, "184535.00");
          await table.getByText("USD 184.535,00", { exact: true }).waitFor();
          return analysis;
        }
        assert(["QUEUED", "RUNNING"].includes(analysis.state), analysis.state);
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
      throw new Error("Comparison did not complete");
    }

    const comma = await saveRate("1,0855", "1.0855");
    const first = await compare(comma);
    await page.getByRole("button", { name: "Ver informe", exact: true }).click();
    const report = page.getByRole("region", { name: "Vista previa del informe" });
    await report.getByRole("button", { name: "Guardar versión del informe" }).waitFor();
    const acknowledge = report.locator('input[name="findings"]');
    if (await acknowledge.count()) await acknowledge.check();
    await report.getByRole("button", { name: "Guardar versión del informe" }).click();
    await report.getByRole("link", { name: "Descargar JSON" }).waitFor();
    const frozen = await get(`/analyses/${first.id}/reports`);
    assert.equal(frozen.status, "FINALIZED");
    await page.getByRole("button", { name: "Volver a la comparación", exact: true }).click();

    if (!await editor.evaluate((node) => node.open)) await editor.locator("summary").click();
    await date.fill(effectiveDate);
    await note.fill(sourceNote);
    const period = await saveRate("1.0855", "1.0855");
    assert.notEqual(comma.id, period.id);
    await compare(period);
    assert.deepEqual((await get(`/analyses/${first.id}`)).result, first.result);
    assert.deepEqual(await get(`/analyses/${first.id}/reports`), frozen);

    if (!await editor.evaluate((node) => node.open)) await editor.locator("summary").click();
    await date.fill(effectiveDate);
    await note.fill(sourceNote);
    await saveRate("0,00000001", "0.00000001");
    console.log("Spanish manual rate inputs, exact conversions, inline errors, precision and frozen report verified.");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
