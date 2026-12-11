const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { setTimeout: sleep } = require("node:timers/promises");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

const fixture = readFileSync("fixtures/sources/generators-inline.txt", "utf8").trimEnd();
const input = JSON.parse(readFileSync(0, "utf8"));

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const anonymous = await (await page.request.get(input.origin + "/api/auth/session")).json();
    const signedIn = await page.request.post(input.origin + "/api/auth/login", {
      data: { username: input.username, password: input.password },
      headers: { Origin: input.origin, "X-CSRF-Token": anonymous.csrf_token },
    });
    assert.equal(signedIn.status(), 200, "Owner sign-in");
    await page.goto(input.origin);
    await page.locator(".rail-new").waitFor();
    await page.getByLabel("Language").selectOption("es");
    const session = await (await page.request.get(input.origin + "/api/auth/session")).json();
    const get = async (path) => {
      const response = await page.request.get(input.origin + "/api" + path);
      assert.equal(response.status(), 200, path);
      return response.json();
    };
    const post = async (path, data, version, key = randomUUID()) => {
      const response = await page.request.post(input.origin + "/api" + path, {
        data, headers: {
          Origin: input.origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": key,
          ...(version === undefined ? {} : { "If-Match": `"${version}"` }),
        },
      });
      assert(response.ok(), `${path} HTTP ${response.status()}`);
      return response.json();
    };
    const wait = async (read, ready) => {
      const end = Date.now() + 75000;
      while (Date.now() < end) {
        const value = await read();
        if (value.state === "FAILED") throw new Error(value.error?.code ?? "Run failed");
        if (ready(value)) return value;
        await sleep(300);
      }
      throw new Error("Timed out waiting for the saved result");
    };
    const settled = (id) => wait(() => get(`/runs/${id}`),
      (item) => ["WAITING_REVIEW", "SUCCEEDED"].includes(item.state));

    async function createCase(text, partial = false) {
      const purchase = await post("/cases", {
        title: partial ? "Controlled incomplete extraction" : "Controlled comparison priorities",
        description: "A generator with at least 1,200 kW COP. Compare price and delivery.", comparison_currency: "USD",
      });
      const caseId = purchase.id;
      await post(`/cases/${caseId}/requirements`, {
        fields: [
          { key: "capacity", label: "Rated capacity", type: "rated_capacity", report_if_missing: true },
          { key: "price", label: "Quotation price", type: "money", report_if_missing: true },
          { key: "delivery_days", label: "Delivery", type: "integer", unit: "days", report_if_missing: true },
          { key: "warranty_months", label: "Warranty", type: "integer", unit: "months", report_if_missing: true },
        ],
        rules: [{ id: "minimum-capacity", field: "capacity", label: "Minimum generator capacity",
          operator: "rated_capacity_at_least", value: "1200", unit: "kW", rating: "COP", mandatory: true }],
        preferences: partial ? [{ field: "normalized_price", direction: "MINIMIZE" }, { field: "delivery_days", direction: "MINIMIZE" }] : [],
        reason: "Controlled ingestion regression requirements",
      }, purchase.version);
      const root = `/cases/${caseId}`;
      const url = `${input.origin}/?case=${caseId}`;
      await page.goto(url + "#case-sources");
      await page.getByLabel("Pega una o varias cotizaciones").fill(text);
      const saved = page.waitForResponse((response) => response.url().endsWith(root + "/sources/text") && response.status() === 202);
      await page.getByRole("button", { name: "Añadir cotizaciones", exact: true }).click();
      const receipt = await (await saved).json();
      await settled(receipt.run_id);
      const source = `/sources/${receipt.resource_id}?case_id=${caseId}`;
      assert.equal((await get(source)).text, text);
      const queue = await get(root + "/quotation-reviews");
      assert.deepEqual(queue.items.map((item) => item.label), partial ? ["A", "B", "C"] : ["A", "B", "C", "A2"]);
      assert.equal(queue.ingestion_issues.length, partial ? 1 : 0);
      return { root, url, source, receipt, queue };
    }

    async function saveReport(analysisId, expectedExplanation) {
      await page.getByRole("button", { name: "Ver informe", exact: true }).click();
      const panel = page.getByRole("region", { name: "Vista previa del informe" });
      if (expectedExplanation) await panel.getByText(expectedExplanation, { exact: true }).waitFor();
      await panel.getByRole("button", { name: "Guardar versión del informe", exact: true }).waitFor();
      const acknowledge = panel.locator('input[name="findings"]');
      if (await acknowledge.count()) await acknowledge.check();
      await panel.getByRole("button", { name: "Guardar versión del informe", exact: true }).click();
      const downloads = panel.getByRole("link", { name: "Descargar Markdown", exact: true });
      await downloads.waitFor();
      const report = await get(`/analyses/${analysisId}/reports`);
      assert.equal(report.status, "FINALIZED");
      const jsonPath = await panel.getByRole("link", { name: "Descargar JSON", exact: true }).getAttribute("href");
      const exported = await (await page.request.get(input.origin + jsonPath)).json();
      const markdownPath = await downloads.getAttribute("href");
      const markdownResponse = await page.request.get(input.origin + markdownPath);
      assert.equal(markdownResponse.status(), 200);
      return { report, exported, markdown: await markdownResponse.text() };
    }

    const full = await createCase(fixture);
    assert.deepEqual(full.queue.items.map((item) => item.duplicate_of), [null, null, null, "A"]);
    const initialIds = full.queue.items.map((item) => item.id);
    const retryPath = `${full.root}/sources/${full.receipt.resource_id}/paste-actions`;
    const retryBody = { mode: "retry", previous_run: full.receipt.run_id };
    const retryKey = randomUUID();
    const retry = await post(retryPath, retryBody, undefined, retryKey);
    assert.equal((await post(retryPath, retryBody, undefined, retryKey)).run_id, retry.run_id);
    await settled(retry.run_id);
    assert.deepEqual((await get(full.root + "/quotation-reviews")).items.map((item) => item.id), initialIds);
    const supplied = (await get(full.source)).extraction.rates[0];
    assert.equal(supplied.rate, "1.10");
    assert.equal(supplied.fictional, true);

    await page.goto(full.url + `&source=${full.receipt.resource_id}#case-sources`);
    await page.getByRole("button", { name: "Ver evidencia de la tasa", exact: true }).click();
    await page.locator("#quote-evidence mark").getByText("Cambio ficticio: 1 EUR = 1,10 USD", { exact: true }).waitFor();
    const summary = page.getByRole("region", { name: "Resumen de cotizaciones" });
    await summary.getByText("Duplicado de A", { exact: true }).waitFor();
    for (const label of ["A", "B", "C", "A2"]) {
      await summary.getByText(`Cotización ${label}`, { exact: true }).waitFor();
    }
    await page.locator(".review-switch").getByRole("button", { name: "Datos", exact: true }).click();
    await page.getByText("Confirmar esta cotización por separado", { exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Datos correctos, siguiente", exact: true }).count(), 0);
    await page.getByRole("button", { name: "Confirmar datos y comparar", exact: true }).press("Enter");
    const found = await wait(() => get(full.root + "/analyses"), (item) => item.items.length === 1);
    const unratedId = found.items[0].id;
    const unrated = await wait(() => get(`/analyses/${unratedId}`), (item) => item.state === "SUCCEEDED");
    const missingCriteria = "No se eligieron criterios comerciales. Elige cómo ordenar las cotizaciones que cumplen.";
    assert.equal(unrated.result.recommendation.code, "NO_COMMERCIAL_PREFERENCES");
    assert.equal(unrated.result.compliant_quote_count, 2);
    await page.getByText(missingCriteria, { exact: true }).waitFor();
    const unrankedReport = await saveReport(unratedId, missingCriteria);
    assert.deepEqual(unrankedReport.exported.content.result.recommendation, unrated.result.recommendation);
    assert(unrankedReport.markdown.replaceAll("\\.", ".").includes(missingCriteria));
    await page.getByRole("button", { name: "Volver a la comparación", exact: true }).click();
    await page.getByRole("button", { name: "Elegir prioridades", exact: true }).click();
    const priorities = page.getByRole("dialog", { name: "¿Qué es más importante para esta compra?" });
    await priorities.getByText("Menor precio comparable", { exact: true }).waitFor();
    await priorities.getByRole("button", { name: "Guardar prioridades", exact: true }).click();
    const rankedList = await wait(() => get(full.root + "/analyses"), (item) => item.items.length === 2);
    const rankedId = rankedList.items.find((item) => item.id !== unratedId).id;
    const analysis = await wait(() => get(`/analyses/${rankedId}`), (item) => item.state === "SUCCEEDED");
    const result = analysis.result;
    const rows = Object.fromEntries(result.rows.map((row) => [row.label, row]));
    assert.equal(result.quotation_count, 4);
    assert.equal(result.unique_quote_count, 3);
    assert.equal(result.duplicate_count, 1);
    assert.equal(result.compliant_quote_count, 2);
    assert.deepEqual(Object.fromEntries(Object.entries(rows).map(([label, row]) => [label, row.normalized_price.amount])),
      { A: "185000.00", B: "160000.00", C: "187000.00", A2: "185000.00" });
    assert.equal(rows.A2.canonical_quote_revision_id, rows.A.quote_revision_id);
    assert.equal(rows.A2.compliance, "DUPLICATE");
    assert.equal(rows.A.compliance, "COMPLIANT");
    assert.equal(rows.B.compliance, "CLARIFICATION_REQUIRED");
    assert.equal(rows.C.compliance, "COMPLIANT");
    assert.equal(result.preliminary_candidate, rows.A.quote_revision_id);
    assert.equal(result.recommendation.code, "RECOMMENDED");
    assert.deepEqual(result.recommendation.criteria.map(({ display_label }) => display_label),
      ["Lowest comparable price", "Fastest delivery"]);
    assert.deepEqual(result.commercial_differences[0].deltas_from_candidate, {
      normalized_price: "2000.00", delivery_days: "14",
    });
    assert.equal(analysis.fx_snapshot.id, supplied.snapshot_id);
    assert.equal(analysis.fx_snapshot.mode, "PROVIDED");
    assert.equal(analysis.fx_snapshot.effective_date, null);
    const table = page.getByRole("region", { name: "Resultados de las cotizaciones" });
    await table.getByText("Duplicado de A", { exact: true }).waitFor();
    await page.getByRole("heading", { name: "Recomendación preliminar: Cotización A" }).waitFor();
    await page.getByText("Prioridades", { exact: true }).waitFor();
    await page.getByText(/USD 2\.000.*14 días/).first().waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.setViewportSize({ width: 1280, height: 900 });
    const rankedExplanation = "Ocupa el primer lugar entre las ofertas comparables con los criterios guardados.";
    const report = await saveReport(analysis.id, rankedExplanation);
    assert.deepEqual(report.report.recommendation, result.recommendation);
    assert.deepEqual(report.exported.content.result.recommendation, result.recommendation);
    assert.equal(report.report.content.inputs.quotes.length, 4);
    const copy = report.report.content.inputs.quotes.find((quote) => quote.definition.quotation_label === "A2");
    assert.equal(copy.definition.source_duplicate.canonical_quote_revision_id, rows.A.quote_revision_id);
    assert.match(copy.definition.source_duplicate.evidence.excerpt, /A2: copia exacta de A/);
    assert.equal(report.exported.content.result.unique_quote_count, 3);
    assert.match(report.markdown, /A2 \| Duplicado de A \| USD 185000/);
    assert.match(report.markdown, /14 días antes/);
    assert.match(report.markdown, /USD 2000/);
    assert(report.markdown.replaceAll("\\.", ".").includes(rankedExplanation));

    const reviewed = await get(full.root + "/quotation-reviews");
    const runsBeforePriorityEdit = (await get(full.source)).runs;
    const rate = await post(full.root + "/fx-snapshots", {
      mode: "MANUAL", base_currency: "EUR", quote_currency: "USD", rate: "1.0855",
      effective_date: "2025-12-08", source_note: "Controlled comparison priority fixture",
    });
    await page.goto(full.url + `&rate=${rate.id}#case-comparison`);
    await page.getByRole("button", { name: "Comparar cotizaciones", exact: true }).click();
    await page.getByRole("heading", { name: "Recomendación preliminar: Cotización C" }).waitFor();
    const changedRateList = await get(full.root + "/analyses");
    const priceFirst = await get(`/analyses/${changedRateList.items[0].id}`);
    assert.equal(priceFirst.result.rows.find((row) => row.label === "C").normalized_price.amount, "184535.00");
    assert.equal(priceFirst.fx_snapshot.id, rate.id);
    let priorityEditProviderCalls = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && /\/sources\/|\/setups\/|\/assistant/.test(new URL(request.url()).pathname)) {
        priorityEditProviderCalls++;
      }
    });
    await page.getByRole("button", { name: "Cambiar prioridades", exact: true }).click();
    const priorityRows = priorities.getByRole("list").filter({ hasText: "Prioridad 1" }).getByRole("listitem");
    await priorityRows.nth(1).getByRole("button", { name: "Subir prioridad", exact: true }).press("Enter");
    await priorities.getByText(/Primero elegiremos la entrega más rápida/).waitFor();
    assert.match(await priorityRows.first().textContent(), /Entrega más rápida/);
    await priorities.getByRole("button", { name: "Guardar prioridades", exact: true }).click();
    await page.getByRole("heading", { name: "Recomendación preliminar: Cotización A" }).waitFor();
    const editedList = await get(full.root + "/analyses");
    const deliveryFirst = await get(`/analyses/${editedList.items[0].id}`);
    assert.equal(deliveryFirst.fx_snapshot.id, rate.id);
    assert.equal(deliveryFirst.result.preliminary_candidate, rows.A.quote_revision_id);
    assert.deepEqual(deliveryFirst.recommendation.criteria.map(({ display_label }) => display_label),
      ["Fastest delivery", "Lowest comparable price"]);
    assert.deepEqual(await get(full.root + "/quotation-reviews"), reviewed);
    assert.deepEqual((await get(full.source)).runs, runsBeforePriorityEdit);
    assert.equal(priorityEditProviderCalls, 0);
    const editedReport = await saveReport(deliveryFirst.id, rankedExplanation);
    assert.deepEqual(editedReport.exported.content.result.recommendation, deliveryFirst.recommendation);
    assert(editedReport.markdown.indexOf("1. Entrega más rápida") < editedReport.markdown.indexOf("2. Menor precio comparable"));
    assert.equal((await get(`/analyses/${analysis.id}/reports`)).id, report.report.id);
    console.log("Price and delivery priorities, both fixed rates, preserved facts, and immutable reports verified.");

    await page.reload();
    await page.getByRole("button", { name: "Ver informe", exact: true }).click();
    await page.getByRole("link", { name: "Descargar Markdown", exact: true }).waitFor();
    assert.equal((await get(`/analyses/${deliveryFirst.id}/reports`)).id, editedReport.report.id);
    await page.getByRole("region", { name: "Vista previa del informe" })
      .getByText("Entrega más rápida", { exact: true }).waitFor();
    assert.equal((await get(full.source)).text, fixture);
    assert.equal((await get(full.root + "/quotes")).items.length, 4);
    await page.goto(full.url + "#quotation-review");
    await page.getByText("4 de 4 registros de cotización revisados", { exact: true }).waitFor();
    await page.getByText("El total de revisión incluye los duplicados.", { exact: true }).waitFor();

    const before = await get(full.root + "/quotation-reviews");
    const b = before.items.find((item) => item.label === "B");
    const bDraft = await get(`/proposals/${b.id}`);
    await post(`/proposals/${b.id}/confirm`, {
      changes: { delivery_days: 15 }, reason: "Controlled owner correction",
      acknowledged_findings: [], reviewed_evidence_ids: bDraft.definition.evidence.map((entry) => entry.id),
    }, bDraft.revision);
    const corrected = await get(`/proposals/${b.id}`);
    const a = before.items.find((item) => item.label === "A");
    const aDraft = await get(`/proposals/${a.id}`);
    const correctedCanonical = await post(`/proposals/${a.id}/confirm`, {
      changes: { delivery_days: 22 }, reason: "Controlled correction to the canonical quotation",
      acknowledged_findings: [], reviewed_evidence_ids: aDraft.definition.evidence.map((entry) => entry.id),
    }, aDraft.revision);
    const currentSource = await get(full.source);
    await settled((await post(retryPath, { mode: "retry", previous_run: currentSource.runs[0].id })).run_id);
    assert.deepEqual(await get(`/proposals/${b.id}`), corrected);
    const ready = await get(full.root + "/quotation-reviews");
    assert.deepEqual(ready.items.map((item) => item.id), initialIds);
    assert.equal((await get(full.root + "/quotes")).items.length, 4);
    const relations = await get(full.root + "/duplicate-decisions");
    assert.equal(relations.decisions.find((item) => item.quote_revision_id === rows.A2.quote_revision_id).canonical_quote_revision_id,
      correctedCanonical.revision_id);
    assert.equal((await get(`/analyses/${analysis.id}/reports`)).id, report.report.id);
    console.log("Exact browser flow, source rate, copy provenance, recommendation, reports, reload and retry verified.");

    const partial = await createCase(fixture.replace("copia exacta de A.", "copia exacta de Z."), true);
    await page.goto(partial.url + "#quotation-review");
    const warning = page.getByRole("region", { name: "La extracción está incompleta" });
    await warning.getByText("No se pudo vincular A2 con Z.", { exact: true }).waitFor();
    await warning.getByRole("button", { name: "Revisar procesamiento de la fuente" }).click();
    await page.getByRole("button", { name: "Reintentar extracción", exact: true }).first().waitFor();
    await page.getByRole("button", { name: "Confirmar datos y comparar", exact: true }).click();
    const partialList = await wait(() => get(partial.root + "/analyses"), (item) => item.items.length === 1);
    const incomplete = await wait(() => get(`/analyses/${partialList.items[0].id}`), (item) => item.state === "SUCCEEDED");
    assert.equal(incomplete.result.preliminary_candidate, null);
    assert.equal(incomplete.result.compliant_quote_count, 2);
    await warning.getByText("No se pudo vincular A2 con Z.", { exact: true }).waitFor();
    const partialReport = await saveReport(incomplete.id);
    assert.deepEqual(partialReport.exported.content.result.ingestion_issues[0].unresolved_copies, [{ label: "A2", target: "Z" }]);
    assert.match(partialReport.markdown, /La extracción está incompleta/);
    assert.match(partialReport.markdown, /No se pudo vincular A2 con Z/);
    console.log("Partial extraction, targeted recovery, suppressed recommendation and saved report verified.");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
