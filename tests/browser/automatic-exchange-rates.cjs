const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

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
    const api = input.origin + "/api";
    const session = await (await page.request.get(api + "/auth/session")).json();
    assert(session.authenticated);

    async function get(path) {
      const response = await page.request.get(api + path);
      assert.equal(response.status(), 200, path);
      return response.json();
    }

    function post(path, data, version) {
      return page.request.post(api + path, { data, headers: {
        Origin: input.origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID(),
        ...(version === undefined ? {} : { "If-Match": `"${version}"` }),
      } });
    }

    async function create(path, data, version) {
      const response = await post(path, data, version);
      assert.equal(response.status(), 201, path);
      return response.json();
    }

    async function makeCase(currency, currencies, name, description = "") {
      const item = await create("/cases", { title: name, description, comparison_currency: currency });
      const root = "/cases/" + item.id;
      const requirements = await create(root + "/requirements", {
        fields: [{ key: "price", label: "Quotation price", type: "money", report_if_missing: true }],
        rules: [], preferences: [{ field: "normalized_price", direction: "MINIMIZE" }], reason: "FX verification",
      }, item.version);
      const revisions = [];
      for (const [index, quoted] of currencies.entries()) {
        const source = await create(root + "/sources/form", { label: `Supplier ${index + 1}`,
          fields: { price: { amount: String(100 + index), currency: quoted } } });
        const quote = await create("/proposals/" + source.proposal_id + "/confirm", {
          reviewed_evidence_ids: [], acknowledged_findings: [],
        }, 1);
        revisions.push(quote.revision_id);
      }
      await page.goto(`${input.origin}/?case=${item.id}#case-comparison`);
      await page.getByRole("heading", { name, exact: true }).waitFor();
      return { root, item, payload: { quote_revision_ids: revisions, requirements_revision_id: requirements.id,
        duplicate_decision_ids: [] } };
    }

    async function oneSavedComparison(root) {
      await page.getByRole("region", { name: "Resultados de las cotizaciones" }).waitFor({ timeout: 90000 });
      const { items } = await get(root + "/analyses");
      assert.equal(items.length, 1);
      return get("/analyses/" + items[0].id);
    }

    const primary = page.getByRole("button", { name: "Comparar cotizaciones", exact: true });
    const same = await makeCase("USD", ["USD", "USD"], "FX fixture with one currency");
    await primary.press("Enter");
    const unconverted = await oneSavedComparison(same.root);
    assert.equal(unconverted.fx_snapshot, null);
    assert.equal(unconverted.result.rows[0].normalized_price.direction, "IDENTITY");
    await page.getByText(/Compararemos los precios en dólar estadounidense \(USD\)/i).waitFor();
    assert.equal(await page.locator("#comparison-exchange-rates").count(), 0);
    assert.deepEqual((await get(same.root + "/fx-snapshots")).items, []);

    const example = "Un generador de al menos 1.200 kW COP. Comparar precio y entrega.";
    const fixture = await makeCase("COP", ["EUR", "USD", "COP"], "FX exercise with COP comparisons", example);
    const rateChoice = page.getByLabel("Tasa para el ejercicio");
    await rateChoice.waitFor();
    assert.equal(await rateChoice.inputValue(), "exercise");
    assert(await primary.isDisabled());
    await page.locator("#exercise-cop-rate").fill("4000");
    await primary.click();
    const fictional = await oneSavedComparison(fixture.root);
    assert.equal(fictional.result.comparison_currency, "COP");
    assert.deepEqual(fictional.fx_snapshots.map((item) => item.rate).sort(), ["1.10", "4000"]);
    assert(fictional.fx_snapshots.every((item) => item.mode === "PROVIDED" && item.effective_date === null));
    const fictionalRows = Object.fromEntries(fictional.result.rows.map((row) => [row.label, row.normalized_price]));
    assert.deepEqual(Object.values(fictionalRows).map((row) => row.amount).sort(), ["102.00", "404000.00", "440000.00"]);
    assert.equal(fictional.fx_cross_rates[0].base_currency, "EUR");
    assert.equal(fictional.fx_cross_rates[0].quote_currency, "COP");
    assert.equal(fictional.fx_cross_rates[0].rate_ids.length, 2);
    await page.getByText(/Tasa cruzada calculada/).waitFor();
    await page.getByRole("button", { name: "Ver informe", exact: true }).click();
    await page.getByRole("region", { name: "Vista previa del informe" }).getByText(/Tasa cruzada calculada/).waitFor();
    console.log("Same currency and the two fictional rates passed, including the saved COP cross and report.");

    const manual = await makeCase("COP", ["EUR", "USD"], "FX comparison with two owner rates");
    const eur = await create(manual.root + "/fx-snapshots", { mode: "MANUAL", base_currency: "EUR",
      quote_currency: "USD", rate: "1.10", effective_date: "2025-12-08", source_note: "Controlled owner EUR/USD rate" });
    const cop = await create(manual.root + "/fx-snapshots", { mode: "MANUAL", base_currency: "USD",
      quote_currency: "COP", rate: "4000", effective_date: "2025-12-08", source_note: "Controlled owner USD/COP rate" });
    await page.goto(`${input.origin}/?case=${manual.item.id}&rate=${eur.id}#case-comparison`);
    await page.locator("#comparison-exchange-rates summary").click();
    await page.getByRole("checkbox", { name: /1 USD = 4000 COP/ }).check();
    await primary.click();
    const chosen = await oneSavedComparison(manual.root);
    assert.deepEqual(chosen.fx_snapshots.map((rate) => rate.id).sort(), [eur.id, cop.id].sort());
    assert(chosen.fx_snapshots.every((rate) => rate.mode === "MANUAL"));
    console.log("Both owner-selected rates were frozen and used without contacting either provider.");
    if (!input.live_fx) return;

    const live = await makeCase("COP", ["EUR", "USD", "COP"], "FX exercise choosing official exchange rates", example);
    await rateChoice.selectOption("market");
    const requests = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && request.url().endsWith(live.root + "/analyses")) requests.push(request);
    });
    await page.route("**/api/runs/*", (route) => route.fulfill({
      status: 503, json: { detail: "The exchange rate could not be retrieved." },
    }), { times: 1 });
    await primary.press("Enter");
    await page.getByRole("alert").getByText("No pudimos obtener la tasa de cambio.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Reintentar comparación", exact: true }).click();
    const external = await oneSavedComparison(live.root);
    assert.equal(requests.length, 3);
    assert.equal(external.fx_snapshots.length, 2);
    assert(external.fx_snapshots.every((rate) => rate.mode === "EXTERNAL" && rate.response_hash.length === 64));
    assert(external.fx_snapshots.some((rate) => rate.source_url === "https://www.datos.gov.co/resource/32sa-8pi3.json"));
    assert(external.fx_snapshots.some((rate) => rate.source_url === "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"));
    assert.equal(external.fx_cross_rates[0].rate_ids.length, 2);
    await page.reload();
    await page.getByRole("region", { name: "Resultados de las cotizaciones" }).waitFor();
    assert.equal(requests.length, 3);
    assert.deepEqual((await get("/analyses/" + external.id)).fx_snapshots, external.fx_snapshots);
    console.log("The real choice retrieved ECB and Colombian TRM, calculated EUR/COP, and retained both snapshots.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
