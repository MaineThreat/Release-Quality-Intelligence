// Playwright config for the DevPlat Console. Two real servers: one shared by the workflow tests (each test uses
// unique names, so tests run fully in parallel), and one that nothing writes to, for the empty state.
// retries = 0 on purpose: a red run must mean a real bug. Flakes are surfaced by a separate --repeat-each run in CI.
const { defineConfig } = require("@playwright/test");
const path = require("node:path");

const SRC = path.resolve(__dirname, "../../src");
const PY = process.env.PYTHON || "python3";
const env = { ...process.env, PYTHONPATH: SRC, PLATFORM_TOKEN: "dev-token" };

module.exports = defineConfig({
  testDir: ".",
  fullyParallel: true,
  workers: process.env.CI ? 4 : 2,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: [["list"], ["junit", { outputFile: "../../results/platform/playwright-junit.xml" }]],
  outputDir: "../../results/platform/playwright",
  use: { baseURL: "http://127.0.0.1:8097", trace: "off", screenshot: "only-on-failure" },
  webServer: [
    { command: `${PY} -m devplat.server --port 8097`, url: "http://127.0.0.1:8097/health", env, reuseExistingServer: false },
    { command: `${PY} -m devplat.server --port 8096`, url: "http://127.0.0.1:8096/health", env, reuseExistingServer: false },
  ],
});
