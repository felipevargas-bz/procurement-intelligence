const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

const reference = readFileSync("fixtures/sources/generators-pasted-es.txt", "utf8");
const prose = "De Taller Horizonte recibimos un generador de 850 kW PRP por EUR 92.500, con entrega en 8 días y garantía de 18 meses. " +
  "Por separado, Equipos Estuario propone 900 kW COP por USD 101.250, con entrega en 11 días y garantía no indicada.";
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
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
    const domain = `${input.origin}/api`;
    const session = await (await page.request.get(`${domain}/auth/session`)).json();
    async function json(path, data, version) {
      const response = data === undefined ? await page.request.get(domain + path) : await page.request.post(domain + path, {
        data, headers: { Origin: input.origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID(),
          ...(version === undefined ? {} : { "If-Match": `"${version}"` }) },
      });
      if (!response.ok()) throw new Error(`HTTP ${response.status()} for ${path}: ${(await response.json()).detail ?? "request failed"}`);
      return response.json();
    }
    async function waitUntil(operation, predicate, timeout = 75000) {
      const end = Date.now() + timeout;
      do {
        const value = await operation();
        if (predicate(value)) return value;
        await delay(1000);
      } while (Date.now() < end);
      throw new Error("Timed out waiting for the saved result");
    }
    const queue = page.locator(".source-workspace").filter({ has: page.locator("#add-title") });
    const { historicalCase, historicalSource } = input;
    if (historicalCase && historicalSource) {
      await page.goto(`${input.origin}/?case=${historicalCase}&source=${historicalSource}#case-sources`);
      const originalPath = `/sources/${historicalSource}?case_id=${historicalCase}`;
      const original = await json(originalPath);
      if (original.extraction?.extraction_status === "FAILED") {
        await queue.getByText("Texto guardado. No pudimos extraer las cotizaciones automáticamente.").waitFor();
        assert.equal(await queue.getByText("Untitled quotation").count(), 0);
        assert.equal(await queue.getByRole("button", { name: "Ingresar datos manualmente" }).count(), 1);
        if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/failure-mobile.png`, fullPage: true });
        await queue.getByRole("button", { name: "Reintentar extracción" }).press("Enter");
      }
      const recovered = await waitUntil(() => json(originalPath), (item) => item.extraction?.extraction_status === "COMPLETE");
      assert.equal(recovered.text, original.text);
      assert(recovered.proposals.some((offer) => offer.label === "A"));
      console.log(`Observed source repaired in place with untouched original evidence: ${historicalSource}.`);
    }

    const schema = {
      fields: [
        { key: "capacity", label: "Rated capacity", type: "rated_capacity", report_if_missing: true },
        { key: "price", label: "Quotation price", type: "money", report_if_missing: true },
        { key: "delivery_days", label: "Delivery", type: "integer", unit: "days", report_if_missing: true },
        { key: "warranty_months", label: "Warranty", type: "integer", unit: "months", report_if_missing: true },
      ],
      rules: [{ id: "minimum-capacity", field: "capacity", label: "Minimum generator capacity",
        operator: "rated_capacity_at_least", value: "1200", unit: "kW", rating: "COP", mandatory: true }],
      preferences: [{ field: "normalized_price", direction: "MINIMIZE" }, { field: "delivery_days", direction: "MINIMIZE" }],
    };
    const testCase = await json("/cases", { title: "Synthetic pasted quotations verification", description: "", comparison_currency: "USD" });
    const root = `/cases/${testCase.id}`;
    const requirement = await json(`${root}/requirements`, { ...schema, reason: "Synthetic regression" }, testCase.version);
    await page.goto(`${input.origin}/?case=${testCase.id}#case-sources`);

    async function paste(value) {
      await page.getByLabel("Pega una o varias cotizaciones").fill(value);
      const response = page.waitForResponse((item) => item.url().endsWith(`${root}/sources/text`) && item.request().method() === "POST");
      await page.getByRole("button", { name: "Añadir cotizaciones", exact: true }).press("Enter");
      const accepted = await response;
      assert.equal(accepted.status(), 202);
      const receipt = await accepted.json();
      console.log(`Pasted source ${receipt.resource_id}, run ${receipt.run_id}.`);
      return {
        ...receipt, path: `/sources/${receipt.resource_id}?case_id=${testCase.id}`,
        actions: `${root}/sources/${receipt.resource_id}/paste-actions`,
      };
    }

    const receipt = await paste(reference);
    const batch = await waitUntil(() => json(receipt.path), (item) => item.extraction);
    assert.equal(batch.text, reference);
    assert.equal(batch.extraction.extraction_status, "COMPLETE");
    assert.equal(batch.extraction.method, "source_text");
    assert.deepEqual(batch.proposals.map((offer) => offer.label).sort(), ["A", "A2", "B", "C"]);
    const [copy] = batch.extraction.duplicate_references;
    assert.deepEqual([copy.label, copy.target, copy.resolved], ["A2", "A", true]);
    assert.equal(copy.evidence.excerpt, "A2: copia exacta de A");
    assert.equal(copy.target_proposal_id, batch.proposals.find((offer) => offer.label === "A").id);
    assert.equal(copy.proposal_id, batch.proposals.find((offer) => offer.label === "A2").id);
    const [foundRate] = batch.extraction.rates;
    assert.deepEqual([foundRate.base_currency, foundRate.quote_currency, foundRate.rate, foundRate.fictional], ["EUR", "USD", "1.10", true]);
    await queue.getByText("Hay 4 cotizaciones listas para revisar.", { exact: true }).waitFor();
    await queue.getByRole("button", { name: "Cotización C", exact: true }).waitFor();
    await queue.getByText("1 EUR = 1,10 USD", { exact: true }).waitFor();
    await queue.getByRole("button", { name: "Ver evidencia de la tasa" }).press("Enter");
    await page.locator(".source-text mark").getByText("Cambio ficticio: 1 EUR = 1,10 USD", { exact: true }).waitFor();
    const review = page.locator(".source-workspace").filter({ has: page.locator("#review-title") });
    await review.getByText("Fuentes y procesamiento", { exact: true }).click();
    await review.getByRole("button", { name: "Usar esta tasa proporcionada" }).press("Enter");
    await page.waitForFunction(() => new URL(location.href).searchParams.has("rate"));
    const rateId = new URL(page.url()).searchParams.get("rate");
    const storedRate = await json(`/fx-snapshots/${rateId}`);
    assert.equal(storedRate.effective_date, null);
    assert.equal(storedRate.rate, "1.10");
    assert.equal(storedRate.mode, "PROVIDED");
    assert.equal((await json(receipt.actions, { mode: "rate", rate_id: foundRate.id })).id, rateId);

    const proposals = {};
    const bounds = [
      [0, reference.indexOf("; B:")],
      [reference.indexOf("B:"), reference.indexOf("; C:")],
      [reference.indexOf("C:"), reference.indexOf("; A2:")],
    ];
    for (const offer of batch.proposals) {
      const record = await json(`/proposals/${offer.id}`);
      proposals[offer.label] = record;
      const [start, end] = bounds["ABC".indexOf(offer.label === "A2" ? "A" : offer.label)];
      for (const field of record.definition.facts) {
        for (const pointer of field.evidence_refs) {
          const evidence = record.definition.evidence.find((item) => item.id === pointer);
          assert(evidence.start >= start && evidence.end <= end);
          assert.equal(reference.slice(evidence.start, evidence.end), evidence.excerpt);
          assert.equal(evidence.source_id, receipt.resource_id);
          assert.equal(evidence.source_revision, 1);
        }
      }
    }
    const fact = (label, field) => proposals[label].definition.facts.find((item) => item.field === field);
    assert.deepEqual(fact("A", "capacity").value, { amount: "1200", unit: "kW", rating: "COP" });
    assert.deepEqual(fact("B", "capacity").value, { amount: "1500", unit: "kVA", rating: "PRP" });
    assert.deepEqual(fact("C", "price").value, { amount: "170000", currency: "EUR" });
    assert.equal(fact("B", "warranty_months").missing_kind, "NOT_PROVIDED");
    assert.equal(fact("C", "warranty_months").missing_kind, "EXPLICIT_UNKNOWN");
    const quotationChooser = review.locator("#review-quotation-choice");
    await quotationChooser.selectOption(proposals.C.id);
    await review.locator("#quote-facts").getByText("No indicada en la cotización", { exact: true }).waitFor();
    await review.locator("#quote-facts .review-facts").getByRole("button", { name: "Ver Garantía en el original" }).press("Enter");
    await page.locator(".source-text mark").getByText("garantía no indicada", { exact: true }).waitFor();
    await quotationChooser.selectOption(proposals.B.id);
    await review.locator("#quote-facts").getByText("No indicada en la cotización", { exact: true }).waitFor();
    await page.reload();
    await review.getByRole("heading", { name: "Cotización B", exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.getByLabel("Idioma").selectOption("en");
    await review.getByRole("heading", { name: "Quotation B", exact: true }).waitFor();
    await review.locator(".review-switch").getByRole("button", { name: "Original", exact: true }).press("Enter");
    await review.getByRole("button", { name: "View full text" }).press("Enter");
    await page.waitForFunction((expected) => document.querySelector("#quote-evidence .source-text")?.textContent === expected, reference);
    await review.locator(".review-switch").getByRole("button", { name: "Facts", exact: true }).press("Enter");
    await page.getByLabel("Language").selectOption("es");
    await review.getByRole("heading", { name: "Cotización B", exact: true }).waitFor();
    if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/review-mobile.png`, fullPage: true });
    await page.setViewportSize({ width: 1440, height: 900 });
    if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/review-desktop.png`, fullPage: true });

    const confirmed = {};
    for (const [label, offer] of Object.entries(proposals)) {
      confirmed[label] = await json(`/proposals/${offer.id}/confirm`, {
        reviewed_evidence_ids: offer.definition.evidence.map((item) => item.id),
        acknowledged_findings: offer.acknowledgements,
      }, offer.revision);
    }
    const decisions = await json(`${root}/duplicate-decisions`);
    const comparison = await json(`${root}/analyses`, {
      quote_revision_ids: Object.values(confirmed).map((item) => item.revision_id),
      requirements_revision_id: requirement.id, fx_snapshot_id: rateId,
      duplicate_decision_ids: decisions.decisions.filter((item) => item.decision === "CONFIRM").map((item) => item.id),
    });
    const analysis = await waitUntil(() => json(`/analyses/${comparison.resource_id}`), (value) => value.result);
    const byLabel = Object.fromEntries(analysis.result.rows.map((row) => [row.label, row]));
    assert.equal(analysis.result.unique_quote_count, 3);
    assert.equal(analysis.result.preliminary_candidate, confirmed.A.revision_id);
    assert.equal(byLabel.B.compliance, "CLARIFICATION_REQUIRED");
    assert.equal(byLabel.C.normalized_price.amount, "187000.00");
    assert.equal(byLabel.A.rules[0].status, "PASS");
    assert.equal(byLabel.C.rules[0].status, "PASS");
    const corrected = await json(`/proposals/${proposals.A.id}/revisions`, {
      mode: "MANUAL", changes: { delivery_days: 22 }, reason: "Synthetic owner correction",
    }, proposals.A.revision);
    const retry = await json(receipt.actions, { mode: "retry", previous_run: receipt.run_id });
    await waitUntil(() => json(`/runs/${retry.run_id}`), (item) => item.state === "WAITING_REVIEW");
    const replay = await json(receipt.path);
    assert.deepEqual(replay.proposals.map((offer) => offer.id).sort(), batch.proposals.map((offer) => offer.id).sort());
    assert.equal(replay.extraction.reconciliation.length, 1);
    assert.equal((await json(receipt.actions, { mode: "retry", previous_run: receipt.run_id })).run_id, retry.run_id);
    const saved = await json(`/proposals/${proposals.A.id}`);
    assert.equal(saved.revision, corrected.revision);
    assert.equal(saved.definition.facts.find((item) => item.field === "delivery_days").value, 22);
    assert.equal((await json(`${root}/quotes`)).items.length, 4);
    console.log(`Exact specification passed via the real browser and API in case ${testCase.id}. Correction survived extraction retry.`);

    await page.getByRole("button", { name: "Añade cotizaciones" }).press("Enter");
    const partialReceipt = await paste("Oferta Delta: 1.300 kW COP por USD 198.000. Entrega 15 días.\nOferta Sigma: El proveedor remitirá una propuesta.");
    const partial = await waitUntil(() => json(partialReceipt.path), (item) => item.extraction);
    assert.equal(partial.extraction.extraction_status, "PARTIAL");
    assert.equal(partial.proposals.length, 1);
    assert.equal(partial.extraction.unresolved_fragments.length, 1);
    await queue.getByText("Algunas cotizaciones están listas para revisar.", { exact: false }).waitFor();
    assert.equal(partial.extraction.unresolved_fragments[0].evidence.excerpt.includes("remitirá"), true);

    const failedReceipt = await paste("Oferta Pendiente: El proveedor todavía no ha enviado los datos.");
    const failed = await waitUntil(() => json(failedReceipt.path), (item) => item.extraction);
    assert.equal(failed.extraction.extraction_status, "FAILED");
    assert.equal(failed.runs[0].state, "FAILED");
    assert.equal(failed.proposals.length, 0);
    await queue.getByText("Texto guardado. No pudimos extraer las cotizaciones automáticamente.").waitFor();
    await queue.getByRole("button", { name: "Ingresar datos manualmente" }).press("Enter");
    await review.getByRole("heading", { name: "Cotización sin título" }).waitFor();
    const manual = await json(failedReceipt.path);
    assert.equal(manual.proposals.filter((item) => item.manual).length, 1);
    assert.equal(manual.text, failed.text);
    console.log("Partial and failed extraction showed distinct Spanish states; manual recovery kept the original.");

    if (input.liveProvider) {
      await page.getByRole("button", { name: "Añade cotizaciones" }).press("Enter");
      const proseReceipt = await paste(prose);
      const result = await waitUntil(() => json(proseReceipt.path), (item) => item.extraction, 100000);
      if (!["COMPLETE", "PARTIAL"].includes(result.extraction.extraction_status)) {
        throw new Error(`Live prose segmentation did not complete: ${result.extraction.error_code ?? "no verified offers"}`);
      }
      assert(["provider", "source_text_fallback"].includes(result.extraction.method));
      assert.equal(result.proposals.length, 2);
      const values = await Promise.all(result.proposals.map((offer) => json(`/proposals/${offer.id}`)));
      assert.deepEqual(values.map((item) => item.definition.facts.find((field) => field.field === "price").value).sort((a, b) =>
        a.currency.localeCompare(b.currency)), [{ amount: "92500", currency: "EUR" }, { amount: "101250", currency: "USD" }]);
      await queue.getByRole("complementary", { name: "Cotizaciones", exact: true }).getByRole("list").first().waitFor();
      console.log(`Two independently grounded prose offers from ${result.extraction.method} (provider code ${result.extraction.provider_error_code ?? "none"}): ${proseReceipt.resource_id}.`);
    }
  } finally {
    await browser.close();
  }
})().catch((failure) => { console.error(failure.message); process.exitCode = 1; });
