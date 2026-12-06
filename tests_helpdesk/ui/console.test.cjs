// Browser tests for the HelpDesk console. Starts the real service (with whatever HELPDESK_SEED is set), drives it in
// Chromium, and scans it with axe-core. Exit code 0 = all passed. Screenshots go to ../../results/ui/.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "../..");
const OUT = path.join(ROOT, "results", "ui");
const TOKEN = "ui-test-agent-token-0123456789";
const PY = process.env.PYTHON || "python3";

function freePort() {
  return new Promise((ok) => { const s = net.createServer(); s.listen(0, () => { const p = s.address().port; s.close(() => ok(p)); }); });
}
async function waitUp(base) {
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(base + "/health")).ok) return; } catch { /* starting */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("service did not start");
}
const api = (base, body) => fetch(base + "/api/tickets", { method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body) }).then((r) => r.json());

const results = [];
async function test(name, fn) {
  try { await fn(); results.push([name, "pass"]); console.log("PASS", name); }
  catch (e) { results.push([name, "FAIL"]); console.log("FAIL", name, "-", e.message.split("\n")[0]); }
}
function assert(c, m) { if (!c) throw new Error(m); }

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const srv = spawn(PY, ["-m", "helpdesk.cli", "serve", "--port", String(port)],
    { env: { ...process.env, HELPDESK_AGENT_TOKEN: TOKEN }, stdio: "inherit" });
  const browser = await chromium.launch();
  try {
    await waitUp(base);
    const page = await browser.newPage({ viewport: { width: 1100, height: 900 } });
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("dialog", (d) => { errors.push("dialog: " + d.message()); d.dismiss(); });

    await test("customer can submit a ticket with the keyboard only", async () => {
      await page.goto(base);
      await page.keyboard.press("Tab");
      assert(await page.evaluate(() => document.activeElement.id) === "title", "first Tab stop is not the title field");
      await page.keyboard.type("Charged twice");
      await page.keyboard.press("Tab"); await page.keyboard.type("My card was charged twice for the subscription invoice.");
      await page.keyboard.press("Tab"); await page.keyboard.type("ana@example.com");
      await page.keyboard.press("Tab"); await page.keyboard.press("Enter");
      await page.waitForFunction(() => /Ticket #\d+ created/.test(document.getElementById("msg").textContent));
      const msg = await page.textContent("#msg");
      assert(msg.includes("billing"), `unexpected confirmation: ${msg}`);
    });

    const xss = '<img src=x onerror="window.__xss=1"><b>bold</b>';
    await api(base, { title: xss, body: "Error 500 when saving.", customer_email: "eve@example.com" });
    await api(base, { title: "Phishing", body: "Phishing emails are being sent from your domain.", customer_email: "bo@example.com" });

    await test("queue is refused without the agent token", async () => {
      await page.fill("#token", "wrong-token");
      await page.click("#load");
      await page.waitForFunction(() => document.getElementById("msg").textContent.includes("401"));
      assert(await page.locator("#rows tr").count() === 0, "rows rendered without authentication");
    });

    await test("agent sees every ticket, security marked as needing a human", async () => {
      await page.fill("#token", TOKEN);
      await page.click("#load");
      await page.waitForSelector("#rows tr");
      assert(await page.locator("#rows tr").count() === 3, "expected 3 rows");
      assert((await page.textContent("#msg")) === "Loaded 3 tickets.", "status message not updated");
      const sec = page.locator("#rows tr", { hasText: "Phishing" });
      assert((await sec.locator(".badge").textContent()) === "needs human", "security ticket not flagged");
    });

    await test("ticket titles are rendered as text, never as HTML (stored XSS)", async () => {
      const cell = page.locator("#rows tr").nth(1).locator("td").nth(1);
      assert((await cell.textContent()) === xss, "title text was altered");
      assert(await cell.locator("*").count() === 0, "title produced HTML elements");
      assert(!(await page.evaluate(() => window.__xss)), "injected script ran");
    });

    await test("filter by status", async () => {
      await page.selectOption("#filter", "new");
      await page.click("#load");
      await page.waitForFunction(() => document.querySelectorAll("#rows tr").length === 1);
    });

    await test("axe-core: no accessibility violations (WCAG 2.1 A/AA)", async () => {
      await page.selectOption("#filter", "");
      await page.click("#load");
      await page.waitForSelector("#rows tr");
      await page.evaluate(fs.readFileSync(require.resolve("axe-core/axe.min.js"), "utf8"));
      const r = await page.evaluate(() => window.axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] }));
      fs.writeFileSync(path.join(OUT, "axe.json"), JSON.stringify(r.violations, null, 2));
      assert(r.violations.length === 0, r.violations.map((v) => `${v.id} (${v.nodes.length})`).join(", "));
    });

    await test("no script errors or dialogs", async () => { assert(errors.length === 0, errors.join("; ")); });
    await page.screenshot({ path: path.join(OUT, "console.png"), fullPage: true });
  } finally {
    await browser.close();
    srv.kill();
  }
  fs.writeFileSync(path.join(OUT, "ui-results.json"), JSON.stringify(results, null, 2));
  const failed = results.filter((r) => r[1] !== "pass").length;
  console.log(`${results.length - failed}/${results.length} UI tests passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
