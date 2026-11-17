// Exercises the actual merged application. No responses are mocked.
// Drives the Angular web app (apps/web): sidebar pages, not tabs.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const { chromium } = createRequire(path.resolve(__dirname, "../apps/web/package.json"))("playwright-core");
const out = path.resolve("data/verification/new-sources");
fs.mkdirSync(out, { recursive: true });

/** Open a page from the sidebar. */
const open = (page, name) => page.getByRole("navigation").getByRole("link", { name, exact: true }).click();

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_EXECUTABLE ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe", headless: true });
  const checks = [], errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    page.on("pageerror", error => errors.push(String(error)));
    await page.goto(process.env.EAI_VERIFY_URL || "http://127.0.0.1:18741", { waitUntil: "networkidle" });
    const assets = page.locator(".side .list button");
    const filter = page.getByRole("searchbox", { name: "Filter displayed assets" });

    await open(page, "Estate lineage");
    await page.getByLabel("System", { exact: true }).selectOption("shopizer");
    await page.getByRole("button", { name: "GET /api/v1/auth/orders", exact: true }).click();
    // The selected asset's source evidence opens expanded.
    await page.locator(".side .node pre").filter({ hasText: "OrderApi" }).waitFor();
    await page.getByRole("button", { name: "Trace this asset", exact: true }).click();
    await filter.fill("OrderRepositoryImpl.listByStore");
    await assets.filter({ hasText: "OrderRepositoryImpl.listByStore" }).first().waitFor();
    await page.screenshot({ path: path.join(out, "shopizer-lineage.png") });
    checks.push("Shopizer appears in estate overview; endpoint evidence and repository trace open");

    await page.getByRole("button", { name: "Estate overview", exact: true }).click();
    await page.getByLabel("System", { exact: true }).selectOption("saleswarehouse");
    await page.getByLabel("Asset type", { exact: true }).selectOption("package");
    await page.getByRole("button", { name: "master_load_all", exact: true }).click();
    await page.getByRole("button", { name: "Trace this asset", exact: true }).click();
    await filter.fill("Load_Silver_SalesDetails");
    await assets.filter({ hasText: "Load_Silver_SalesDetails" }).first().waitFor();
    await filter.fill("");
    await page.screenshot({ path: path.join(out, "saleswarehouse-packages.png") });
    checks.push("Sales warehouse package order and child packages visible");

    await open(page, "Workspaces");
    await page.getByRole("link", { name: /BI developers and analysts/ }).click();
    const model = page.locator("details.model").filter({ has: page.locator("summary b", { hasText: /^Power Bi dashboard datawarehouse$/ }) });
    await model.locator("summary").click();
    const measure = model.locator(".measure").filter({ has: page.locator("code", { hasText: /^\[Total Sales\]$/ }) });
    await measure.locator("pre").waitFor();
    assert.match(await measure.locator("pre").innerText(), /SUM|sales_amount/i);
    await measure.getByRole("button", { name: "lineage", exact: true }).click();
    const map = page.locator("#ws-map eai-map-view");
    await map.locator(".canvas svg").first().waitFor();
    await map.locator(".side .list").getByText(/source_crm\/sales_details\.csv/).first().waitFor();
    checks.push("Actual sales PBIX model, DAX and upstream CSV dependency displayed");

    // The chat is the home page: a new conversation, then its sources panel holds "Trace a cited source".
    await page.getByRole("button", { name: "New chat", exact: true }).click();
    await page.getByLabel("Search in", { exact: true }).selectOption("shopizer");
    // Retrieval, like the model and answer length, is in the composer's Settings panel.
    await page.getByRole("button", { name: "Settings", exact: true }).click();
    await page.getByRole("dialog", { name: "Answer settings" }).getByLabel("Retrieval", { exact: true }).selectOption("hybrid");
    await page.getByRole("button", { name: "Close settings", exact: true }).click();
    await page.getByPlaceholder("Ask about your tables, pipelines, code or reports…")
      .fill("Explain OrderApi.list and the customer order endpoint");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await page.locator(".msg.assistant .meta").last().waitFor();
    assert.equal(await page.locator(".msg.assistant .note.error").count(), 0);
    await page.waitForURL(/\/c\/[0-9a-f]{16}$/);  // the conversation was saved under its own address
    await page.locator(".msg.assistant .meta button", { hasText: "sources" }).last().click();
    await page.getByText("Trace a cited source", { exact: true }).last().click();
    await page.locator("eai-answer-trace eai-lineage-view svg").first().waitFor();
    assert.equal(await page.locator(".note.error").count(), 0);
    checks.push("Free-form Shopizer question returns real source extracts and opens a cited chat diagram");

    // This server intentionally has no model: inspect schema/rows, never manufacture an answer.
    const schema = await page.request.get(new URL("/api/workspace/schema?system=wideworldimporters",
      process.env.EAI_VERIFY_URL || "http://127.0.0.1:18741").href);
    assert.equal(schema.status(), 200);
    const body = await schema.json();
    const rowCounts = new Map(body.objects.map(obj => [obj.name.toLowerCase(), obj.sample_rows]));
    assert.equal(rowCounts.get("wideworldimportersdw.fact.sale"), 228265);
    assert.equal(rowCounts.get("wideworldimportersdw.dimension.city"), 116295);
    assert.equal(rowCounts.get("wideworldimportersdw.dimension.date"), 1461);
    fs.writeFileSync(path.join(out, "warehouse-schema.json"), JSON.stringify(body, null, 2));
    await open(page, "Data");
    await page.getByLabel("Sample database", { exact: true }).selectOption("wideworldimporters");
    await page.getByRole("button", { name: "Run checks for wideworldimporters", exact: true }).click();
    await page.getByText("Tax-inclusive sales reconcile", { exact: true }).waitFor();
    assert.equal(await page.locator(".qr").count(), 8);
    assert.equal(await page.locator(".qr .qr-head .badge.ok").count(), 8);
    checks.push("WWI schema shows restored row counts; all eight real warehouse quality checks pass");
    await page.getByLabel("Business metric", { exact: true }).selectOption("wideworldimporters/warehouse_sales_totals");
    await page.getByLabel("From", { exact: true }).fill("2015-01-01");
    await page.getByLabel("Through", { exact: true }).fill("2015-12-31");
    await page.getByRole("button", { name: "Run metric", exact: true }).click();
    const result = page.locator(".result-card");
    await result.locator(".status .badge.ok").waitFor();
    assert.match(await result.innerText(), /53991490\.45/);
    assert.match(await result.innerText(), /71898/);
    checks.push("Versioned warehouse metric applies actual date filters and returns tax-exclusive sales with no LLM");
    await page.getByPlaceholder("Ask a question about the sample data…")
      .fill("Which state had the highest total warehouse profit in calendar year 2016 and how much?");
    await page.getByRole("button", { name: "Ask the data", exact: true }).click();
    await result.getByText(/651489\.4/).first().waitFor();
    assert.match(await result.innerText(), /Texas/);
    assert.match(await result.innerText(), /0 model calls/);
    checks.push("Free-text dated profit/state question routes to approved SQL and returns the real answer with no LLM");
    await page.screenshot({ path: path.join(out, "warehouse-operations.png") });
    assert.deepEqual(errors, []);
    fs.writeFileSync(path.join(out, "browser.json"), JSON.stringify({ status: "passed", verified_at: new Date().toISOString(),
      checks, page_errors: errors, scope: "Actual merged sources/index, no mocked responses; chat uses extractive fallback. LLM answer quality is evaluated separately." }, null, 2));
    console.log("Merged-source browser checks passed:", checks.length);
  } catch (error) {
    fs.writeFileSync(path.join(out, "browser.json"), JSON.stringify({ status: "failed", checks, page_errors: errors, error: String(error) }, null, 2));
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
