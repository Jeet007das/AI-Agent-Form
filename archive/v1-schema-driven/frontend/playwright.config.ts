import { defineConfig } from "@playwright/test";

// Browser E2E: a backend on :8001 with the deterministic mock LLM, and Vite on :5174 proxying to it.
// Uses the installed Google Chrome (channel "chrome"), so no browser download is needed.
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  fullyParallel: false,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:5174",
    channel: "chrome",
    headless: true,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command:
        "cd ../backend && LLM_PROVIDER=mock LLM_MODEL=mock .venv/bin/uvicorn app.main:create_app --factory --port 8001 --log-level warning",
      url: "http://127.0.0.1:8001/health/ready",
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // A separate test server alongside any dev server you have running, hence --bypass-lock.
      command: "npx vite --port 5174 --strictPort --bypass-lock",
      url: "http://localhost:5174",
      env: { API_PROXY_TARGET: "http://127.0.0.1:8001", VITE_DEV_TENANT: "e2e-tenant" },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
