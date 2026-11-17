// Run against a local verification instance containing the synthetic CommerceOps estate.
// Requires playwright-core and a local Chrome installation; no LLM or external account is used.
// Drives the Angular web app (apps/web): sidebar pages, not tabs.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const { chromium } = createRequire(path.resolve(__dirname, "../apps/web/package.json"))("playwright-core");

/** Open a page from the sidebar. */
const open = (page, name) => page.getByRole("navigation").getByRole("link", { name, exact: true }).click();

(async () => {
  const base = process.env.EAI_VERIFY_URL || "http://127.0.0.1:18741";
  const out = path.resolve("data/verification");
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_EXECUTABLE || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: true,
  });
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    page.on("pageerror", (error) => errors.push(String(error)));
    await page.goto(base, { waitUntil: "networkidle" });
    await open(page, "Estate lineage");
    await page.getByLabel("Group by", { exact: true }).selectOption("workspace");
    await page.getByRole("heading", { name: /^Commerce Operations/ }).waitFor();
    await page.getByRole("heading", { name: /^Finance Review/ }).waitFor();
    await page.getByLabel("Workspace", { exact: true }).selectOption({ label: "Finance Review" });
    await page.getByRole("button", { name: "Revenue Review", exact: true }).first().waitFor();
    assert.equal(await page.getByRole("button", { name: "Commerce Sales", exact: true }).count(), 0);
    await page.screenshot({ path: path.join(out, "workspace-groups.png") });

    await open(page, "Data");
    await page.getByRole("button", { name: "Run checks for commerceops", exact: true }).click();
    await page.getByText("Missing orders against arrival manifest", { exact: true }).waitFor();
    const duplicate = page.locator(".qr").filter({ has: page.getByText("Duplicate landed orders", { exact: true }) });
    await duplicate.getByText(/· executed /).waitFor();
    await duplicate.getByRole("button", { name: "Commerce Sales", exact: true }).waitFor();
    await duplicate.getByRole("button", { name: "Revenue Review", exact: true }).waitFor();
    const badge = await duplicate.locator(".qr-head .badge").evaluate((element) => {
      const style = getComputedStyle(element);
      return { foreground: style.color, background: style.backgroundColor };
    });
    assert.notEqual(badge.foreground, badge.background, "Failure status text must be readable");
    await duplicate.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(out, "quality-impact.png") });
    await duplicate.getByRole("button", { name: "Open runbook: Daily commerce operations", exact: true }).click();
    await page.getByRole("button", { name: "Commerce sales freshness runbook", exact: true }).click();
    // The selected asset's source evidence opens expanded.
    await page.locator(".side .node pre").filter({ hasText: "scheduled daily at 02:30" }).waitFor();

    await open(page, "Data");
    await page.getByLabel("Business metric", { exact: true }).selectOption("commerceops/net_revenue");
    await page.getByLabel("From", { exact: true }).fill("2026-11-13");
    await page.getByLabel("Through", { exact: true }).fill("2026-11-13");
    await page.getByRole("button", { name: "Run metric", exact: true }).click();
    await page.getByRole("cell", { name: "5000", exact: true }).waitFor();
    assert.deepEqual(errors, []);
    fs.writeFileSync(path.join(out, "browser-estate.json"), JSON.stringify({
      status: "passed", verified_at: new Date().toISOString(),
      checks: ["workspace grouping", "workspace filtering", "missing orders", "quality execution timestamps", "two affected reports",
        "linked runbook source evidence", "date-filtered metric"],
      page_errors: errors,
      scope: "Local application with synthetic data; no live Power BI account, Desktop or LLM answer-quality check.",
    }, null, 2) + "\n");
    console.log("Browser verification passed: workspace groups, filtering, timestamps, report impact, runbook evidence and metric.");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  const out = path.resolve("data/verification");
  fs.mkdirSync(out, { recursive: true });
  fs.writeFileSync(path.join(out, "browser-estate.json"), JSON.stringify({
    status: "failed", verified_at: new Date().toISOString(), error: String(error),
  }, null, 2) + "\n");
  console.error(error);
  process.exitCode = 1;
});
