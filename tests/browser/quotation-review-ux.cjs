const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

const fixture = "A:\n1.200 kW COP, USD 185.000, entrega 21 días, garantía 12 meses; B:\n" +
  "1.500 kVA PRP, USD 160.000, entrega 14 días; C: 1.250 kW COP, EUR\n" +
  "170.000, entrega 35 días, garantía no indicada; A2: copia exacta de A.\nCambio ficticio: 1 EUR = 1,10 USD.";
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await page.goto(input.origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.locator(".rail-new").waitFor();
    await page.getByLabel("Language").selectOption("es");
    const domain = input.origin + "/api";
    const session = await (await page.request.get(domain + "/auth/session")).json();
    assert(session.authenticated);
    const headers = (version) => ({ Origin: input.origin, "X-CSRF-Token": session.csrf_token,
      "Idempotency-Key": randomUUID(), ...(version === undefined ? {} : { "If-Match": `"${version}"` }) });
    async function get(path) {
      const response = await page.request.get(domain + path);
      assert.equal(response.status(), 200, path);
      return response.json();
    }
    async function post(path, data, version) {
      const response = await page.request.post(domain + path, { data, headers: headers(version) });
      if (!response.ok()) throw new Error(`${path} returned ${response.status()}`);
      return response.json();
    }
    async function waitFor(operation, ready) {
      const until = Date.now() + 30000;
      while (Date.now() < until) {
        const result = await operation();
        if (ready(result)) return result;
        await sleep(350);
      }
      throw new Error("Saved result did not reach the expected state.");
    }

    const unconfigured = await post("/cases", { title: "Fixture without requirements", description: "", comparison_currency: "USD" });
    await page.goto(`${input.origin}/?case=${unconfigured.id}#case-comparison`);
    await page.getByText("Elige los requisitos que se usarán para comparar.", { exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Comparar cotizaciones", exact: true }).count(), 0);
    await page.getByRole("button", { name: "Revisar requisitos", exact: true }).press("Enter");
    await page.getByRole("heading", { name: "Requisitos", exact: true }).waitFor();

    const testCase = await post("/cases", { title: "Controlled quotation review", description: "", comparison_currency: "USD" });
    const root = `/cases/${testCase.id}`;
    const requirement = await post(`${root}/requirements`, {
      fields: [
        { key: "capacity", label: "Rated capacity", type: "rated_capacity", report_if_missing: true },
        { key: "price", label: "Quotation price", type: "money", report_if_missing: true },
        { key: "delivery_days", label: "Delivery", type: "integer", unit: "days", report_if_missing: true },
        { key: "warranty_months", label: "Warranty", type: "integer", unit: "months", report_if_missing: true },
      ],
      rules: [{ id: "minimum-capacity", field: "capacity", label: "Minimum generator capacity",
        operator: "rated_capacity_at_least", value: "1200", unit: "kW", rating: "COP", mandatory: true }],
      preferences: [{ field: "normalized_price", direction: "MINIMIZE" }, { field: "delivery_days", direction: "MINIMIZE" }],
      reason: "Controlled test requirements",
    }, testCase.version);
    await page.goto(`${input.origin}/?case=${testCase.id}#case-sources`);
    await page.getByLabel("Pega una o varias cotizaciones").fill(fixture);
    const pasted = page.waitForResponse((response) => response.url().endsWith(`${root}/sources/text`) && response.status() === 202);
    await page.getByRole("button", { name: "Añadir cotizaciones", exact: true }).press("Enter");
    const accepted = await (await pasted).json();
    const sourcePath = `/sources/${accepted.resource_id}?case_id=${testCase.id}`;
    const queuePath = `${root}/quotation-reviews`;
    const queue = await waitFor(() => get(queuePath), (value) => value.items.length === 4);
    assert.deepEqual(queue.items.map((item) => item.label), ["A", "B", "C", "A2"]);
    const [a, b, c] = queue.items;
    const source = await get(sourcePath);
    assert.equal(source.text, fixture);
    const providedRateId = source.extraction.rates[0].snapshot_id;
    await page.getByRole("heading", { name: "Hay 4 cotizaciones listas para revisar.", exact: true }).waitFor();
    const duplicate = page.locator(".quote-queue").getByRole("button", { name: /Cotización A2.*Duplicado de A/ });
    await duplicate.waitFor();
    await page.locator(".quote-queue").getByRole("button", { name: "Cotización C", exact: true }).waitFor();
    const intake = page.getByLabel("Pega una o varias cotizaciones");
    await intake.fill("Unsubmitted supplier details");
    await page.getByRole("button", { name: "Añadir más cotizaciones", exact: true }).press("Enter");
    assert.equal(await intake.inputValue(), "Unsubmitted supplier details");
    await page.waitForFunction(() => document.activeElement?.id === "source-text");
    await page.getByText("Ver texto original", { exact: true }).click();
    assert.equal(await page.locator(".intake-processing .source-text").innerText(), fixture);
    assert.equal(new URL(page.url()).hash, "#case-sources");
    await page.getByRole("button", { name: "Revisar 4 cotizaciones", exact: true }).press("Enter");
    const facts = page.locator("#quote-facts");
    await facts.getByRole("heading", { name: "Cotización A", exact: true }).waitFor();
    await page.waitForFunction(() => document.activeElement?.id === "quote-facts-title");
    assert.equal(new URL(page.url()).searchParams.get("quotation"), a.id);
    assert.equal(new URL(page.url()).hash, "#quotation-review");
    await page.getByRole("button", { name: "Añade cotizaciones", exact: true }).click();
    assert.equal(await intake.inputValue(), "Unsubmitted supplier details");
    await page.getByRole("button", { name: "Revisar 4 cotizaciones", exact: true }).press("Enter");
    await facts.getByRole("heading", { name: "Cotización A", exact: true }).waitFor();
    await page.getByText("0 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await page.getByRole("region", { name: "Resumen de cotizaciones" }).getByText("Duplicado de A", { exact: true }).waitFor();
    assert.equal(await facts.getByRole("checkbox").count(), 0);
    await facts.getByText("1.200 kW COP", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (input.output) await page.screenshot({ path: `${input.output}/quotation-review-mobile.png`, fullPage: true });

    await facts.getByText("Confirmar esta cotización por separado", { exact: true }).press("Enter");
    await facts.getByRole("button", { name: "Datos correctos, siguiente", exact: true }).press("Enter");
    await facts.getByRole("heading", { name: "Cotización B", exact: true }).waitFor();
    await page.getByText("1 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await facts.getByText("Falta aclarar la capacidad en kW COP para comparar.", { exact: true }).waitFor();
    await facts.getByText("No indicada en la cotización", { exact: true }).waitFor();
    await page.waitForFunction(() => document.activeElement?.id === "quote-facts-title");
    await facts.getByRole("button", { name: /Ver .* en el original/ }).first().press("Enter");
    await page.locator("#quote-evidence mark").getByText("1.500 kVA PRP", { exact: true }).waitFor();
    await page.waitForFunction(() => document.activeElement?.id === "quote-evidence-title");
    await page.getByRole("button", { name: "Ver texto completo", exact: true }).press("Enter");
    await page.waitForFunction((expected) => document.querySelector("#quote-evidence .source-text")?.textContent === expected, fixture);
    await page.locator(".review-switch").getByRole("button", { name: "Datos", exact: true }).press("Enter");

    const change = facts.getByRole("button", { name: "Corregir datos", exact: true });
    await change.press("Enter");
    const delivery = facts.getByLabel("Entrega (días)", { exact: true });
    await delivery.fill("15");
    const chooser = page.getByLabel("Seleccionar cotización", { exact: true });
    page.once("dialog", (dialog) => dialog.dismiss());
    await chooser.selectOption(c.id);
    await facts.getByRole("heading", { name: "Cotización B", exact: true }).waitFor();
    assert.equal(await delivery.inputValue(), "15");
    await facts.getByRole("button", { name: "Cancelar cambios", exact: true }).press("Enter");
    await facts.getByText("14 días", { exact: true }).waitFor();
    const before = await get(`/proposals/${b.id}`);
    assert.equal(before.revision, 1);

    await change.press("Enter");
    await delivery.fill("15");
    await facts.getByLabel("¿Por qué corregiste estos datos?").fill("Fixture: revisé la entrega.");
    let requests = 0;
    let firstKey;
    const route = `**/api/proposals/${b.id}/confirm`;
    await page.route(route, async (intercept) => {
      requests++;
      const key = await intercept.request().headerValue("idempotency-key");
      firstKey ??= key;
      assert.equal(key, firstKey);
      if (requests === 1) return intercept.fulfill({ status: 503, json: { detail: "Request failed." } });
      if (requests === 2) {
        assert.equal((await intercept.fetch()).status(), 201);
        return intercept.abort("failed");
      }
      return intercept.continue();
    });
    const save = facts.getByRole("button", { name: "Guardar revisión y seguir", exact: true });
    await save.press("Enter");
    await facts.getByRole("alert").waitFor();
    assert.equal(await delivery.inputValue(), "15");
    assert.equal((await get(`/proposals/${b.id}`)).revision, 1);
    await page.getByText("1 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await save.press("Enter");
    await facts.getByRole("alert").waitFor();
    assert.equal(await delivery.inputValue(), "15");
    const persisted = await get(`/proposals/${b.id}`);
    assert.equal(persisted.revision, 2);
    await save.press("Enter");
    await facts.getByRole("heading", { name: "Cotización C", exact: true }).waitFor();
    await page.getByText("2 de 4 registros de cotización revisados", { exact: true }).waitFor();
    assert.equal(requests, 3);
    assert.equal((await get(`/proposals/${b.id}`)).revision, 2);
    assert.equal(persisted.definition.facts.find((fact) => fact.field === "delivery_days").owner_assertion.previous_value, 14);
    assert.equal((await get(sourcePath)).text, fixture);
    const stale = await page.request.post(`${domain}/proposals/${b.id}/confirm`, {
      headers: headers(1), data: { reason: "Stale fixture correction", changes: { delivery_days: 16 },
        acknowledged_findings: [], reviewed_evidence_ids: persisted.definition.evidence.map((entry) => entry.id) },
    });
    assert.equal(stale.status(), 412);

    await page.reload();
    await facts.getByRole("heading", { name: "Cotización C", exact: true }).waitFor();
    await page.getByText("2 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await page.setViewportSize({ width: 1440, height: 900 });
    if (input.output) await page.screenshot({ path: `${input.output}/quotation-review-desktop.png`, fullPage: true });
    await page.getByRole("button", { name: "Comparar y generar informe" }).press("Enter");
    await page.getByRole("button", { name: "Revisar Cotización C", exact: true }).waitFor();
    await page.getByRole("button", { name: "Revisar Cotización C", exact: true }).press("Enter");
    await facts.getByRole("heading", { name: "Cotización C", exact: true }).waitFor();
    await page.getByRole("button", { name: "Confirmar datos y comparar", exact: true }).press("Enter");
    const analyses = await waitFor(() => get(`${root}/analyses`), (value) => value.items.length === 1);
    const analysisId = analyses.items[0].id;
    const analysis = await waitFor(() => get(`/analyses/${analysisId}`), (value) => value.state === "SUCCEEDED");
    assert.equal(analysis.result.unique_quote_count, 3);
    assert.equal(analysis.result.rows.find((item) => item.label === "A2").compliance, "DUPLICATE");
    assert.equal(analysis.result.rows.find((item) => item.label === "B").compliance, "CLARIFICATION_REQUIRED");
    assert.equal(analysis.result.rows.find((item) => item.label === "C").normalized_price.amount, "187000.00");
    assert.equal(analysis.fx_snapshot.id, providedRateId);
    assert.equal(analysis.fx_snapshot.effective_date, null);
    assert.equal(analysis.requirements_revision, requirement.number);

    await page.getByRole("button", { name: "Revisa los datos", exact: true }).press("Enter");
    await page.getByText("4 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await page.getByRole("button", { name: /Cotización A Datos revisados/ }).press("Enter");
    await facts.getByRole("heading", { name: "Cotización A", exact: true }).waitFor();
    await facts.getByText("21 días", { exact: true }).waitFor();
    await facts.getByRole("button", { name: "Corregir datos", exact: true }).press("Enter");
    await page.waitForFunction(() => document.activeElement === document.querySelector(".review-edit-fields input"));
    await delivery.fill("22");
    assert.equal(await delivery.inputValue(), "22");
    await facts.getByLabel("¿Por qué corregiste estos datos?").fill("Fixture: nueva precisión.");
    await facts.getByRole("button", { name: "Guardar cambios", exact: true }).press("Enter");
    await facts.getByText("22 días", { exact: true }).waitFor();
    assert.equal((await get(`/proposals/${a.id}`)).revision, 2);
    assert.equal((await get(`/proposals/${c.id}`)).definition.facts.find((item) => item.field === "warranty_months").value, null);
    const longer = await post(`${root}/sources/text`, { input_kind: "MANUAL_TEXT", language: "es",
      text: "Texto de contexto del proveedor. ".repeat(290) + "\nD: 1.450 kW COP por USD 255.000, entrega 16 días.",
    });
    const longerQueue = await waitFor(() => get(queuePath), (value) => value.items.some((item) => item.source_id === longer.resource_id));
    const extended = longerQueue.items.find((item) => item.source_id === longer.resource_id);
    await page.setViewportSize({ width: 320, height: 750 });
    await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
    await page.goto(`${input.origin}/?case=${testCase.id}&source=${extended.source_id}&quotation=${extended.id}#quotation-review`);
    await facts.getByRole("heading", { name: "Cotización D", exact: true }).waitFor();
    await facts.getByRole("button", { name: /Ver .* en el original/ }).first().press("Enter");
    await page.locator("#quote-evidence mark").getByText("1.450 kW COP", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (input.output) await page.screenshot({ path: `${input.output}/quotation-review-original-dark.png`, fullPage: true });
    console.log(`Browser: three fixture quotations reviewed, contextual original, declined navigation, cancel, failed and lost responses, idempotent retry, reload, currency and requirement gates, comparison and reviewed correction passed. Case ${testCase.id}.`);
  } finally {
    await browser.close();
  }
})().catch((failure) => { console.error(failure.stack); process.exitCode = 1; });
