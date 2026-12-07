// DevPlat Console E2E. Shares product expectations with the other surfaces: defaults come from scenarios.json and
// error text must be exactly what the API returns (the CLI, MCP server and Terraform provider show the same text).
const { test, expect } = require("@playwright/test");
const fs = require("node:fs");
const path = require("node:path");

const SCENARIOS = JSON.parse(fs.readFileSync(path.resolve(__dirname, "../../src/devplat/api/scenarios.json"), "utf8"));
const AXE = require.resolve("axe-core");
const AUTH = { Authorization: "Bearer dev-token" };
const EMPTY = "http://127.0.0.1:8096";

const uniq = (info, base) => `${base}-${info.workerIndex}-${info.repeatEachIndex}-${Date.now() % 100000}`.slice(0, 40);

async function axeViolations(page) {
  await page.addScriptTag({ path: AXE });
  const r = await page.evaluate(async () => (await window.axe.run(document, { resultTypes: ["violations"] })).violations);
  return r.filter((v) => ["serious", "critical"].includes(v.impact)).map((v) => `${v.id}: ${v.help}`);
}

async function create(page, name, opts = {}) {
  await page.fill("#name", name);
  if (opts.region) await page.selectOption("#region", opts.region);
  if (opts.tier) await page.selectOption("#tier", opts.tier);
  if (opts.description) await page.fill("#description", opts.description);
  await page.click("#create-btn");
}

test("empty state explains what to do and passes axe", async ({ page }) => {
  await page.goto(EMPTY + "/console");
  await expect(page.locator("#empty")).toBeVisible();
  await expect(page.locator("#empty")).toContainText("No projects yet");
  await expect(page.locator("#empty code")).toHaveText("plat projects create my-app --region us-east");
  await expect(page.locator("#projects")).toBeHidden();
  expect(await axeViolations(page)).toEqual([]);
});

test("create with defaults shows the same defaults as every other surface", async ({ page }, info) => {
  const name = uniq(info, "ui-defaults");
  await page.goto("/console");
  await create(page, name);
  await expect(page.locator("#status")).toContainText(`Created ${name}`);
  const row = page.locator("tbody tr", { hasText: name });
  await expect(row.locator("td").nth(3)).toHaveText(SCENARIOS.defaults.tier);
  await expect(row.locator("td").nth(4)).toHaveText("");
});

test("a project can be created with the keyboard only", async ({ page }, info) => {
  const name = uniq(info, "ui-keys");
  await page.goto("/console");
  await page.keyboard.press("Tab");
  await expect(page.locator("#name")).toBeFocused();
  await page.keyboard.type(name);
  await page.keyboard.press("Tab"); // region
  await page.keyboard.press("Tab"); // tier
  await page.keyboard.press("Tab"); // description
  await page.keyboard.type("typed");
  await page.keyboard.press("Enter");
  await expect(page.locator("tbody tr", { hasText: name })).toContainText("typed");
});

test("validation errors show the API's message, mark the field and move focus to it", async ({ page, request }) => {
  const api = await request.post("/v1/projects", { headers: AUTH, data: { name: "Bad_Name", region: "us-east" } });
  const expected = (await api.json()).error.message;
  await page.goto("/console");
  await create(page, "Bad_Name");
  await expect(page.getByRole("alert")).toHaveText(expected);
  await expect(page.locator("#name")).toHaveAttribute("aria-invalid", "true");
  await expect(page.locator("#name")).toBeFocused();
  await create(page, "fixed-" + Date.now());
  await expect(page.getByRole("alert")).toBeHidden();
  await expect(page.locator("#name")).not.toHaveAttribute("aria-invalid", "true");
});

test("conflict error copy matches the API exactly", async ({ page, request }, info) => {
  const name = uniq(info, "ui-dup");
  const first = await request.post("/v1/projects", { headers: AUTH, data: { name, region: "us-east" } });
  expect(first.status()).toBe(201);
  const dup = await request.post("/v1/projects", { headers: AUTH, data: { name, region: "us-east" } });
  await page.goto("/console");
  await create(page, name);
  await expect(page.getByRole("alert")).toHaveText((await dup.json()).error.message);
});

test("delete removes the row and announces it", async ({ page }, info) => {
  const name = uniq(info, "ui-del");
  await page.goto("/console");
  await create(page, name, { region: "eu-west", tier: "pro" });
  await page.getByRole("button", { name: `Delete ${name}` }).click();
  await expect(page.locator("#status")).toHaveText(`Deleted ${name}.`);
  await expect(page.locator("tbody tr", { hasText: name })).toHaveCount(0);
});

test("descriptions are rendered as text, not HTML", async ({ page }, info) => {
  const name = uniq(info, "ui-xss");
  const payload = '<img src=x onerror="window.__xss=1">';
  await page.goto("/console");
  await create(page, name, { description: payload });
  await expect(page.locator("tbody tr", { hasText: name }).locator("td").nth(4)).toHaveText(payload);
  expect(await page.evaluate(() => window.__xss)).toBeUndefined();
});

test("populated page passes axe (serious and critical)", async ({ page }, info) => {
  await page.goto("/console");
  await create(page, uniq(info, "ui-axe"), { description: "accessibility" });
  await expect(page.locator("#projects")).toBeVisible();
  expect(await axeViolations(page)).toEqual([]);
});

test("design system v2: controls use --ds tokens and no v1 token is referenced", async ({ page }) => {
  await page.goto("/console");
  const r = await page.evaluate(() => {
    const root = getComputedStyle(document.documentElement);
    const btn = getComputedStyle(document.getElementById("create-btn"));
    const probe = document.createElement("div");
    probe.style.color = root.getPropertyValue("--ds-color-action").trim();
    document.body.append(probe);
    const want = getComputedStyle(probe).color;
    probe.remove();
    const css = [...document.styleSheets].flatMap((s) => [...s.cssRules].map((x) => x.cssText)).join("\n");
    return { bg: btn.backgroundColor, want, legacy: css.match(/var\(--(brand|text-muted|error-red|page-bg|gap-sm)[^)]*\)/g) };
  });
  expect(r.legacy).toBeNull();
  expect(r.bg).toBe(r.want);
});

test("phone width: the page never scrolls sideways (wide tables scroll in their own region)", async ({ page }, info) => {
  // E2E finding X-6: at 375px the form inputs and the projects table pushed the page 92px wide
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto("/console");
  await create(page, uniq(info, "ui-phone"), { description: "a long description that must wrap inside its cell" });
  await expect(page.locator("#projects")).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
