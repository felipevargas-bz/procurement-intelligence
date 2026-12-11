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
    const session = await (await context.request.get(origin + "/api/auth/session")).json();
    const headers = (version) => ({
      Origin: origin, "X-CSRF-Token": session.csrf_token, "Idempotency-Key": randomUUID(),
      ...(version ? { "If-Match": version } : {}),
    });
    const send = (path, data, version) => context.request.post(origin + path, { headers: headers(version), data });
    const read = async (path) => {
      const value = await context.request.get(origin + path);
      assert.equal(value.status(), 200);
      return value.json();
    };
    async function makeCase(label) {
      const response = await send("/api/cases", { title: label, description: "", comparison_currency: "USD" });
      assert.equal(response.status(), 201);
      const item = await response.json();
      const root = `/api/cases/${item.id}`;
      const publish = await send(root + "/requirements", {
        fields: [{ key: "price", type: "money", label: "Price", report_if_missing: true },
                 { key: "delivery_days", type: "integer", label: "Delivery", report_if_missing: true }],
        rules: [], preferences: [], reason: "Synthetic duplicate test",
      }, '"1"');
      assert.equal(publish.status(), 201);
      return root;
    }
    async function offer(root, label, file, amount, commercial) {
      const media = file.endsWith(".pdf") ? "application/pdf" : "text/plain";
      const uploaded = await context.request.post(origin + root + "/sources/upload", {
        headers: headers(),
        multipart: { label, file: { name: file.split("/").at(-1), mimeType: media, buffer: readFileSync(file) } },
      });
      assert.equal(uploaded.status(), 202);
      const accepted = await uploaded.json();
      let run;
      for (let attempt = 0; attempt < 40; attempt++) {
        run = await read(accepted.status_url);
        if (run.state === "WAITING_REVIEW") break;
        assert(["QUEUED","RUNNING","WAITING_RETRY"].includes(run.state), JSON.stringify(run.error));
        await new Promise((resolve) => setTimeout(resolve, 300));
      }
      assert.equal(run.state, "WAITING_REVIEW");
      const path = `/api/proposals/${run.result_ref}`;
      const draft = await send(path + "/revisions", {
        mode: "MANUAL", reason: "Synthetic owner review",
        changes: { price: { currency: "USD", amount }, delivery_days: commercial },
      }, '"1"');
      assert.equal(draft.status(), 201);
      const revision = await draft.json();
      const final = await send(path + "/confirm", {
        reviewed_evidence_ids: [], acknowledged_findings: revision.acknowledgements,
      }, '"2"');
      assert.equal(final.status(), 201);
      return { quote: await final.json(), source: accepted.resource_id, run: accepted.run_id };
    }

    const reference = await makeCase(`Duplicate reference ${Date.now()}`);
    const a = await offer(reference, "A", "fixtures/files/offer-a.pdf", "185000", 21);
    const a2 = await offer(reference, "A2", "fixtures/files/offer-a-copy.pdf", "185000.00", 21);
    const detected = await read(reference + "/duplicate-decisions");
    assert.equal(detected.candidates.length, 1);
    assert.equal(detected.decisions.length, 0);
    const request = {
      quote_revision_id: a2.quote.revision_id, canonical_quote_revision_id: a.quote.revision_id,
      decision: "CONFIRM", reason: "The owner reviewed A2 as a copy of the same quotation.",
    };
    const duplicate = await send(reference + "/duplicate-decisions", request, '"2"');
    assert.equal(duplicate.status(), 201);
    assert.equal((await read(reference + "/duplicate-decisions")).decisions[0].decision, "CONFIRM");
    assert.equal((await read(`/api/sources/${a2.source}`)).label, "A2");

    const cycle = await send(reference + "/duplicate-decisions", {
      ...request, quote_revision_id: a.quote.revision_id, canonical_quote_revision_id: a2.quote.revision_id,
    }, '"3"');
    assert.equal(cycle.status(), 409);
    const reversal = await send(reference + "/duplicate-decisions", {
      ...request, decision: "REJECT", reason: "Synthetic owner reversal",
    }, '"3"');
    assert.equal(reversal.status(), 201);
    assert.equal((await read(reference + "/duplicate-decisions")).decisions[0].decision, "REJECT");

    const independent = await makeCase(`Shared datasheet ${Date.now()}`);
    const d = await offer(independent, "Independent supplier D", "fixtures/adversarial/shared-datasheet.txt", "100", 5);
    const e = await offer(independent, "Independent supplier E", "fixtures/adversarial/shared-datasheet.txt", "125", 6);
    const table = await read(independent + "/duplicate-decisions");
    assert.equal(table.candidates.length, 0);
    assert.equal(table.decisions.length, 0);
    assert.equal((await read(independent + "/quotes")).items.length, 2);
    const cross = await send(independent + "/duplicate-decisions", {
      ...request, quote_revision_id: e.quote.revision_id,
    }, '"2"');
    assert.equal(cross.status(), 404);

    const revised = await send(`/api/quotes/${a2.quote.id}/revisions`, {
      changes: { delivery_days: 25 }, reason: "Revised commercial delivery",
    }, '"1"');
    assert.equal(revised.status(), 201);
    const newDraft = await revised.json();
    const confirmation = await send(`/api/proposals/${newDraft.id}/confirm`, {
      reviewed_evidence_ids: [], acknowledged_findings: newDraft.acknowledgements,
    }, `"${newDraft.revision}"`);
    assert.equal(confirmation.status(), 201);
    assert.equal((await read(reference + "/duplicate-decisions")).decisions.length, 0);
    const stale = await send(reference + "/duplicate-decisions", request, '"4"');
    assert.equal(stale.status(), 412);
    for (const item of [a, a2, d, e]) {
      assert.equal((await read(`/api/sources/${item.source}`)).revision.scan_state, "CLEAN");
    }
    console.log("A/A2 explicit relation, reversal, cycle and stale checks, and independent shared-datasheet offers passed.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
