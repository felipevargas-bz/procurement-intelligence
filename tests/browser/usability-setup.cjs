const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true });
    await page.goto(input.origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    await page.getByRole("link", { name: "New comparison" }).click();
    if (input.checkExample) {
      await page.getByText("Settings and status", { exact: true }).click();
      await page.getByText("Free tier not confirmed · Gemini", { exact: true }).waitFor();
      await page.getByText("Last worker observation", { exact: true }).waitFor();
      await page.getByText("Settings and status", { exact: true }).click();
      const mutations = [];
      page.on("request", (request) => {
        if (request.method() !== "GET" && new URL(request.url()).pathname.startsWith("/api/setups")) {
          mutations.push(request.method());
        }
      });
      const field = page.getByLabel("Describe your purchase");
      const helper = page.getByRole("region", { name: "Example" });
      assert.equal(await field.inputValue(), "");
      assert.equal(await field.getAttribute("placeholder"), "Describe what you need to buy");
      await helper.getByRole("button", { name: "Use this example" }).press("Enter");
      assert.equal(await field.inputValue(), await helper.locator("#purchase-example-copy").innerText());
      assert(await field.evaluate((element) => document.activeElement === element));
      await page.getByText("Example applied. You can edit it.").waitFor();
      await field.fill("Owner's existing purchase description");
      await helper.getByRole("button", { name: "Use this example" }).click();
      await helper.getByRole("button", { name: "Keep my description" }).click();
      assert.equal(await field.inputValue(), "Owner's existing purchase description");
      await page.route("**/api/system/status", (route) => route.fulfill({ status: 503, json: { detail: "Unavailable" } }));
      await page.getByRole("button", { name: "Check AI status again" }).click();
      await page.getByText("Could not check AI assistance. You can enter requirements manually.").waitFor();
      assert.equal(await field.inputValue(), "Owner's existing purchase description");
      assert.deepEqual(mutations, []);
      await page.unroute("**/api/system/status");
      await page.getByRole("button", { name: "Check AI status again" }).click();
      await page.getByText("AI is paused pending Free-tier confirmation. You can enter requirements manually.").waitFor();
      await page.getByLabel("Language").selectOption("es");
      await page.getByRole("region", { name: "Ejemplo" }).getByRole("button", { name: "Usar este ejemplo" }).click();
      await page.getByRole("button", { name: "Reemplazar descripción" }).click();
      assert.match(await page.getByLabel("Describe tu compra").inputValue(), /1\.200 kW COP/);
      await page.getByText("Ejemplo aplicado. Puedes editarlo.").waitFor();
      assert.deepEqual(mutations, []);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      if (input.capture) await page.screenshot({ path: input.capture, fullPage: true });
      await page.getByLabel("Idioma").selectOption("en");
      console.log("Bilingual example, keyboard focus, explicit replacement, no automatic save and status recovery passed.");
    }
    const description = "A generator with at least 1.2 kW COP. Compare prices and delivery.";
    await page.getByLabel("Describe your purchase").fill(description);
    await page.getByRole("button", { name: "Enter requirements manually" }).click();
    await page.getByRole("heading", { name: "Review your comparison setup" }).waitFor();
    assert.match(await page.getByLabel("Comparison title").inputValue(), /1\.2 kW COP/);
    const title = `Synthetic setup ${Date.now()}`;
    await page.getByLabel("Comparison title").fill(title);
    await page.getByLabel("New detail", { exact: true }).fill("Capacity");
    await page.getByLabel("What to collect").selectOption("rated_capacity");
    await page.getByRole("button", { name: "Add detail to collect", exact: true }).click();
    await page.getByLabel("Add a condition for").selectOption("capacity");
    await page.getByLabel("Condition wording").fill("At least 1,200 kW COP");
    await page.getByLabel("Minimum capacity").fill("1.2");
    await page.getByLabel("Operating rating").selectOption("COP");
    await page.getByRole("button", { name: "Save draft" }).click();
    await page.getByText("Setup draft saved.", { exact: true }).waitFor();

    await page.reload();
    const saved = page.getByRole("button", { name: "Continue saved setup" });
    const dialog = page.getByRole("dialog", { name: "What matters most for this purchase?" });
    await saved.or(dialog).waitFor();
    if (await saved.isVisible()) await saved.click();
    await dialog.getByText("Minimum capacity: 1.2 kW COP", { exact: true }).waitFor();
    await dialog.getByRole("button", { name: "Back", exact: true }).click();
    await page.getByRole("button", { name: "Review requirements", exact: true }).click();
    const minimum = page.getByLabel("Minimum capacity");
    assert.equal(await minimum.inputValue(), "1.2");
    assert.equal(await page.getByLabel("What you need").inputValue(), description);
    await page.getByRole("button", { name: "Confirm priorities", exact: true }).click();
    await dialog.waitFor();
    const rows = dialog.getByRole("list").filter({ hasText: "Priority 1" }).getByRole("listitem");
    await rows.last().getByRole("button", { name: "Remove", exact: true }).tap();
    await rows.last().getByRole("button", { name: "Remove", exact: true }).tap();
    assert(await dialog.getByRole("button", { name: "Save priorities and continue" }).isDisabled());
    for (const label of ["Lowest comparable price", "Fastest delivery"]) {
      await dialog.locator("#priority-criterion").selectOption({ label });
      await dialog.getByRole("button", { name: "Add criterion", exact: true }).tap();
    }
    {
      const conflict = "**/api/setups/*/confirm";
      await page.route(conflict, (route) => route.fulfill({ status: 503, json: { detail: "Try again later" } }));
      await dialog.getByRole("button", { name: "Save priorities and continue" }).click();
      await dialog.getByRole("alert").filter({ hasText: "Your choices are still here" }).waitFor();
      await dialog.getByText("Minimum capacity: 1.2 kW COP", { exact: true }).waitFor();
      await page.unroute(conflict);
    }
    const recorded = page.waitForResponse((response) => response.url().includes("/api/setups/") &&
      response.url().endsWith("/confirm") && response.request().method() === "POST");
    await dialog.getByRole("button", { name: "Save priorities and continue" }).dblclick();
    const result = await recorded;
    assert.equal(result.status(), 201);
    const created = await result.json();
    const request = result.request();
    const response = await page.request.post(request.url(), { data: request.postDataJSON(), headers: {
      Origin: input.origin,
      "X-CSRF-Token": await request.headerValue("x-csrf-token"),
      "If-Match": await request.headerValue("if-match"),
      "Idempotency-Key": await request.headerValue("idempotency-key"),
    } });
    assert.equal(response.status(), 201);
    assert.equal((await response.json()).id, created.id);
    assert.equal(created.requirements.number, 1);
    assert.equal(created.requirements.rules.length, 1);
    assert.equal(created.requirements.rules[0].rating, "COP");
    assert.equal(created.requirements.rules[0].value, "1.2");
    assert.equal(created.requirements.preferences.length, 2);
    await page.getByRole("heading", { name: title }).waitFor();
    assert.equal(new URL(page.url()).searchParams.get("case"), created.id);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    console.log("Mobile purchase setup, draft recovery, reviewed requirements and idempotent confirmation passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
