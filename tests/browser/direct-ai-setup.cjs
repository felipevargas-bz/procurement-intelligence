const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  assert(input.billableAuthorized === true || input.freeTierConfirmed === true, "Authorize one real provider call");
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true });
    const page = await context.newPage();
    const login = async () => {
      await page.locator("#username").fill(input.username);
      await page.locator("#password").fill(input.password);
      await page.locator('form[action="/api/auth/login"]').getByRole("button", { name: /Sign in|Iniciar sesión/ }).click();
      await page.locator(".rail-new").waitFor();
    };
    await page.goto(input.origin);
    await login();
    await page.locator(".language-selector").selectOption("es");
    const settings = page.locator(".system-status summary");
    const statusResponse = page.waitForResponse((response) => response.url().endsWith("/api/system/status"));
    await settings.press("Enter");
    assert.equal((await statusResponse).status(), 200);
    if (input.model) await page.getByText(input.model, { exact: false }).waitFor();
    await settings.press("Enter");
    console.log("System status opened by keyboard and left the authenticated workspace active.");

    if (input.failedSetupId) {
      await page.evaluate((id) => sessionStorage.setItem("purchase-creation-id", id), input.failedSetupId);
      await page.reload();
      await page.getByText("No pudimos preparar los requisitos.", { exact: true }).waitFor();
      const description = page.getByLabel("Describe tu compra");
      const retained = await description.inputValue();
      assert(retained.includes("1.200"));
      await page.getByRole("button", { name: "Reintentar preparación" }).press("Enter");
      await page.getByText("Reintentar podría generar otro cargo.").waitFor();
      assert.equal(await description.inputValue(), retained);
      if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/direct-setup-failure-mobile.png`, fullPage: true });
      await context.clearCookies({ name: /owner_session|pi_session/ });
      await settings.click();
      await page.getByText("Tu sesión terminó. Inicia sesión para continuar.").waitFor();
      await login();
      await page.getByText("No pudimos preparar los requisitos.", { exact: true }).waitFor();
      assert.equal(await description.inputValue(), retained);
      await page.getByRole("button", { name: "Continuar manualmente" }).press("Enter");
      await page.getByRole("heading", { name: "Revisa la configuración de tu comparación" }).waitFor();
      assert.equal(await page.getByLabel("Capacidad mínima", { exact: true }).inputValue(), "1200");
      await page.evaluate(() => sessionStorage.removeItem("purchase-creation-id"));
      await page.goto(input.origin);
      await page.locator(".rail-new").waitFor();
      await page.locator(".language-selector").selectOption("es");
      console.log("Historical provider failure, retained input, explicit retry warning, real expired session recovery, and manual route verified.");
    }

    let caseId = input.resumeCaseId;
    if (!caseId) {
      const description = page.getByLabel("Describe tu compra");
      await page.getByRole("button", { name: "Usar este ejemplo" }).waitFor();
      assert.equal(await description.inputValue(), "");
      await page.getByRole("button", { name: "Usar este ejemplo" }).press("Enter");
      assert.match(await description.inputValue(), /1\.200 kW COP/i);
      await description.fill("Necesito un generador con capacidad mínima de 1.200 kW COP.");
      const create = page.getByRole("button", { name: "Preparar requisitos con IA" });
      await create.waitFor();
      if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/direct-setup-intake-mobile.png`, fullPage: true });
      let submissions = 0;
      let setup;
      let submitted;
      let headers;
      await page.route("**/api/setups", async (route) => {
        if (route.request().method() !== "POST") return route.continue();
        submissions++;
        submitted = route.request().postDataJSON();
        headers = {
          Origin: input.origin, "X-CSRF-Token": await route.request().headerValue("x-csrf-token"),
          "Idempotency-Key": await route.request().headerValue("idempotency-key"),
        };
        const response = await route.fetch();
        assert.equal(response.status(), 201);
        setup = await response.json();
        console.log(`Accepted direct operation ${setup.id}, run ${setup.active_run}.`);
        await route.abort("failed");
      });
      let navigationFailures = 0;
      await page.route(/\/api\/cases\/[a-f0-9-]{36}$/, async (route) => {
        if (route.request().method() !== "GET" || navigationFailures >= 2) return route.continue();
        navigationFailures++;
        await route.abort("failed");
      });
      await create.press("Enter");
      await page.getByText(/Preparando los requisitos|consultando el estado de la comparación/).waitFor();
      assert.equal(await create.isDisabled(), true);
      const open = page.getByRole("button", { name: "Abrir la comparación guardada" });
      const failure = page.getByText("No pudimos preparar los requisitos.", { exact: true });
      const dialog = page.getByRole("dialog", { name: "¿Qué es más importante para esta compra?" });
      await dialog.or(failure).waitFor({ timeout: 100000 });
      if (await failure.isVisible() && await page.getByText("La IA devolvió datos que no se pudieron verificar.", { exact: false }).isVisible()) {
        await page.getByRole("button", { name: "Reintentar preparación", exact: true }).press("Enter");
        await failure.waitFor({ state: "hidden" });
        await dialog.or(failure).waitFor({ timeout: 100000 });
      }
      if (await failure.isVisible()) {
        const current = await (await page.request.get(`${input.origin}/api/setups/${setup.id}`)).json();
        const run = await (await page.request.get(`${input.origin}/api/runs/${current.active_run}`)).json();
        throw new Error(`Live provider path failed: ${run.error?.code ?? run.state}`);
      }
      const prepared = await (await page.request.get(`${input.origin}/api/setups/${setup.id}`)).json();
      assert.equal(prepared.case_id, null);
      await dialog.getByText("Capacidad mínima: 1.200 kW COP", { exact: true }).waitFor();
      await dialog.getByText("Compararemos los precios en USD", { exact: true }).waitFor();
      const controls = dialog.getByRole("list").filter({ hasText: "Prioridad 1" });
      assert.match(await controls.getByRole("listitem").first().textContent(), /Menor precio comparable/);
      assert.equal(await page.evaluate(() => document.activeElement?.id), "priorities-title");
      assert(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth));
      await page.keyboard.press("Tab");
      assert(await dialog.evaluate((node) => node.contains(document.activeElement)));
      if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/priority-dialog-mobile.png` });
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
      const reopen = page.getByRole("button", { name: "Confirmar prioridades", exact: true });
      await page.waitForFunction(() => document.activeElement?.id === "resume-priorities");
      await reopen.press("Enter");
      await dialog.waitFor();
      await controls.getByRole("listitem").last().getByRole("button", { name: "Subir prioridad" }).press("Enter");
      await dialog.getByText(/Primero elegiremos la entrega más rápida/).waitFor();
      await controls.getByRole("listitem").first().getByRole("button", { name: "Bajar prioridad" }).press("Enter");
      await dialog.getByText(/Primero elegiremos el menor precio/).waitFor();
      await controls.getByRole("listitem").last().getByRole("button", { name: "Quitar", exact: true }).tap();
      await dialog.locator("#priority-criterion").selectOption({ label: "Entrega más rápida" });
      await dialog.getByRole("button", { name: "Añadir criterio" }).tap();
      assert.equal(await controls.getByRole("listitem").count(), 2);
      await dialog.getByText(/Primero elegiremos el menor precio/).waitFor();
      await page.setViewportSize({ width: 1280, height: 900 });
      if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/priority-dialog-desktop.png` });
      const confirmation = "**/api/setups/*/confirm";
      await page.route(confirmation, (route) => route.fulfill({ status: 503, json: { detail: "Try again later" } }));
      const save = dialog.getByRole("button", { name: "Guardar prioridades y continuar" });
      await save.press("Enter");
      await dialog.getByRole("alert").getByText(/Tus cambios siguen aquí/).waitFor();
      assert.match(await controls.getByRole("listitem").first().textContent(), /Menor precio comparable/);
      await page.unroute(confirmation);
      await save.press("Enter");
      await open.waitFor();
      const stored = await (await page.request.get(`${input.origin}/api/setups/${setup.id}`)).json();
      assert(stored.case_id);
      assert.equal(stored.active_run, prepared.active_run);
      assert.equal(submissions, 1);
      await page.unroute("**/api/setups");
      const repeats = await Promise.all(Array.from({ length: 2 }, () =>
        page.request.post(`${input.origin}/api/setups`, { data: submitted, headers })));
      for (const response of repeats) {
        assert.equal(response.status(), 201);
        const replay = await response.json();
        assert.equal(replay.case_id, stored.case_id);
        assert.equal(replay.active_run, prepared.active_run);
      }
      caseId = stored.case_id;
      await open.press("Enter");
    } else if (input.resumeOperationId) {
      let interrupted = false;
      await page.route(/\/api\/cases\/[a-f0-9-]{36}$/, async (route) => {
        if (interrupted) return route.continue();
        interrupted = true;
        await route.abort("failed");
      });
      await page.evaluate((id) => sessionStorage.setItem("purchase-creation-id", id), input.resumeOperationId);
      await page.goto(input.origin);
    } else {
      await page.goto(`${input.origin}/?case=${caseId}#case-sources`);
    }
    const heading = page.getByRole("heading", { name: "Añadir cotizaciones", exact: true });
    await heading.waitFor();
    if (!input.resumeCaseId || input.resumeOperationId) await page.waitForFunction(() => document.activeElement?.id === "add-title");
    assert.equal(new URL(page.url()).searchParams.get("case"), caseId);
    assert.equal(new URL(page.url()).hash, "#case-sources");
    if (!input.resumeCaseId || input.resumeOperationId) await page.getByText("Comparación creada. Ahora agrega tus cotizaciones.").waitFor();
    await page.getByText("Capacidad mínima: 1.200 kW COP").waitFor();
    assert.equal(await page.getByRole("button", { name: "Crear comparación", exact: true }).count(), 0);
    const detail = await (await page.request.get(`${input.origin}/api/cases/${caseId}`)).json();
    assert.equal(detail.comparison_currency, "USD");
    assert.equal(detail.requirements.number, 1);
    assert.equal(detail.requirements.rules.length, 1);
    assert.equal(detail.requirements.rules[0].value, "1200");
    assert.equal(detail.requirements.rules[0].rating, "COP");
    assert.equal(detail.requirements.rules[0].unit, "kW");
    assert.equal(detail.unresolved_requirements.length, 0);
    assert.equal(await page.locator(".workbench-breadcrumb > span").last().textContent(), detail.title);
    assert.match(await page.locator('.workbench-stages [aria-current="step"]').textContent(), /Añade cotizaciones/);
    assert.equal(await page.locator('.rail-recents [aria-current="true"] > span').textContent(), detail.title);
    assert.match(detail.title, /generador/i);
    assert(!/[. …-]$/.test(detail.title), `Review incomplete title: ${detail.title}`);
    assert(detail.requirements.preferences.some(({ field }) => field === "normalized_price"));
    assert(detail.requirements.preferences.some(({ field }) => field === "delivery_days"));
    if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/direct-setup-success-mobile.png`, fullPage: true });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.reload();
    await heading.waitFor();
    await page.getByText("Capacidad mínima: 1.200 kW COP").waitFor();
    await page.setViewportSize({ width: 1440, height: 900 });
    if (input.evidenceDir) await page.screenshot({ path: `${input.evidenceDir}/direct-setup-success-desktop.png`, fullPage: true });
    await page.getByRole("button", { name: "Editar requisitos", exact: true }).press("Enter");
    await page.getByRole("button", { name: "Guardar requisitos para comparar" }).waitFor();
    console.log(`Persisted Spanish requirements, reload, mobile reflow and editor passed for ${caseId}. Title: ${detail.title}`);
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error.message); process.exitCode = 1; });
