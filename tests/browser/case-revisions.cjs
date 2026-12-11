const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { randomUUID } = require("node:crypto");
const { chromium } = require(process.env.PROCUREMENT_PLAYWRIGHT || "playwright-core");

(async () => {
  const input = JSON.parse(readFileSync(0, "utf8"));
  const browser = await chromium.launch({ executablePath: process.env.PROCUREMENT_BROWSER, headless: true });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const origin = input.origin;
    await page.goto(origin);
    await page.getByLabel("Username").fill(input.username);
    await page.getByLabel("Password", { exact: true }).fill(input.password);
    await page.getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: "Owner workspace" }).waitFor();

    const title = `Workstations ${randomUUID().slice(0, 8)}`;
    const login = await (await context.request.get(origin + "/api/auth/session")).json();
    const receipt = await context.request.post(origin + "/api/cases", {
      headers: { Origin: origin, "X-CSRF-Token": login.csrf_token, "Idempotency-Key": randomUUID() },
      data: { title, description: "Synthetic non-generator procurement", comparison_currency: "USD" },
    });
    assert.equal(receipt.status(), 201);
    const caseData = await receipt.json();
    await page.goto(origin + `/?case=${caseData.id}`);
    await page.getByRole("heading", { name: title }).waitFor();
    await page.getByText("No mandatory requirements configured.").waitFor();
    assert.equal(receipt.headers()["etag"], '"1"');

    const definition = {
      fields: [{ key: "memory_gb", label: "Memory", type: "integer", unit: "GB", report_if_missing: true }],
      rules: [{ id: "ram", label: "Minimum memory", operator: "gte", field: "memory_gb", value: 32, mandatory: true }],
      preferences: [],
    };
    await page.getByRole("button", { name: "Add field" }).click();
    await page.getByLabel("Field key").fill("memory_gb");
    await page.getByLabel("Field label").fill("Memory");
    await page.getByLabel("Field type").selectOption("integer");
    await page.getByLabel("Unit", { exact: true }).fill("GB");
    await page.getByRole("button", { name: "Add rule" }).click();
    await page.getByLabel("Rule field").selectOption("memory_gb");
    await page.getByLabel("Rule label").fill("Minimum memory");
    await page.getByLabel("Rule value", { exact: true }).fill("32");
    await page.getByLabel("Revision reason").fill("Initial synthetic specification");
    await page.getByRole("button", { name: "Save requirements for comparison" }).click();
    await page.getByText("Requirements ready").waitFor();

    const session = await (await context.request.get(origin + "/api/auth/session")).json();
    const resource = origin + `/api/cases/${caseData.id}`;
    const versionHeaders = (key, version) => ({
      Origin: origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": key, "If-Match": version,
    });
    const key = randomUUID();
    const revision = { ...definition, reason: "Increase synthetic threshold",
      rules: [{ ...definition.rules[0], value: 48 }] };
    const changes = await context.request.post(resource + "/requirements", {
      data: revision, headers: versionHeaders(key, '"2"'),
    });
    assert.equal(changes.status(), 201);
    const replay = await context.request.post(resource + "/requirements", {
      data: revision, headers: versionHeaders(key, '"2"'),
    });
    assert.equal(replay.status(), 201);
    assert.deepEqual(await replay.json(), await changes.json());

    const conflict = await context.request.post(resource + "/requirements", {
      data: { ...revision, reason: "Different request with the same key" }, headers: versionHeaders(key, '"3"'),
    });
    assert.equal(conflict.status(), 409);

    const stale = await context.request.patch(resource, {
      data: { description: "Stale update" }, headers: versionHeaders(randomUUID(), '"2"'),
    });
    assert.equal(stale.status(), 412);
    const unsafe = await context.request.post(resource + "/requirements", {
      data: { ...revision, rules: [{ ...definition.rules[0], operator: "eval" }] },
      headers: versionHeaders(randomUUID(), '"3"'),
    });
    assert.equal(unsafe.status(), 422);

    const old = await (await context.request.get(resource + "/requirements/1")).json();
    assert.equal(old.rules[0].value, 32);
    const current = await (await context.request.get(resource)).json();
    assert.equal(current.requirements.rules[0].value, 48);
    const listed = await (await context.request.get(origin + "/api/cases?limit=1")).json();
    assert.equal(listed.items.length, 1);
    console.log("Browser case creation and requirements, immutable revision, replay and stale update passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
