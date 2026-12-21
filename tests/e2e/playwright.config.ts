import { existsSync, readFileSync } from "node:fs";
import { defineConfig } from "@playwright/test";

// A self-contained stack on its own ports (so it never collides with a running demo):
//   host API :8201 on the *_test database, assistant :8101 with the deterministic mock model, gateway :8091.
// Build the apps first: `npm run build` at the repository root.
// E2E_LOOKUP=host|mcp runs the same scenarios with the optional lookup provider switched on (mcp also starts the
// read-only MCP facade on :8301), to show the widget-verified behaviour is identical on every lookup path.
const ROOT = "../..";
const LOOKUP = process.env.E2E_LOOKUP ?? "none";
const MCP_TOKEN = "e2e-only-token-0123456789";
const lookupEnv: Record<string, string> =
  LOOKUP === "mcp"
    ? { LOOKUP_PROVIDER: "mcp", MCP_URL: "http://127.0.0.1:8301/mcp", MCP_API_TOKEN: MCP_TOKEN }
    : LOOKUP === "host"
      ? { LOOKUP_PROVIDER: "host", HOST_API_URL: "http://127.0.0.1:8201" }
      : { LOOKUP_PROVIDER: "none" };
const mcpServer =
  LOOKUP === "mcp"
    ? [
        {
          command: `cd ${ROOT}/services/mcp-lookup && .venv/bin/uvicorn app.server:app --port 8301 --log-level warning`,
          url: "http://127.0.0.1:8301/health/ready",
          env: { APP_ENV: "test", HOST_API_URL: "http://127.0.0.1:8201", MCP_API_TOKEN: MCP_TOKEN },
          reuseExistingServer: false,
          timeout: 60_000,
        },
      ]
    : [];

function testDatabaseUrl(): string {
  if (process.env.HOST_TEST_DATABASE_URL) return process.env.HOST_TEST_DATABASE_URL;
  const env = existsSync(`${ROOT}/.env`) ? readFileSync(`${ROOT}/.env`, "utf8") : "";
  const url =
    /^HOST_DATABASE_URL=(.+)$/m.exec(env)?.[1]?.trim() ?? "postgresql://app:change_me@localhost:5432/host_demo";
  return url.replace(
    /\/([^/?]+)(\?.*)?$/,
    (_, name: string, query = "") => `/${name.replace(/_test$/, "")}_test${query}`,
  );
}

export default defineConfig({
  testDir: "specs",
  timeout: 90_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:8091",
    channel: "chrome",
    headless: true,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: `cd ${ROOT}/services/host-api && .venv/bin/uvicorn app.main:app --port 8201 --log-level warning`,
      url: "http://127.0.0.1:8201/health/ready",
      env: { HOST_DATABASE_URL: testDatabaseUrl(), HOST_LATENCY_MS: "150" },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    ...mcpServer,
    {
      command: `cd ${ROOT}/services/assistant && .venv/bin/uvicorn app.main:app --port 8101 --log-level warning`,
      url: "http://127.0.0.1:8101/health/ready",
      env: {
        APP_ENV: "test",
        LLM_MODEL: "mock",
        LOG_LEVEL: "WARNING",
        RATE_LIMIT_TURNS_PER_MINUTE: "1000",
        ...lookupEnv,
      },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `node ${ROOT}/infra/gateway/server.mjs`,
      url: "http://127.0.0.1:8091/",
      env: { GATEWAY_PORT: "8091", ASSISTANT_URL: "http://127.0.0.1:8101", HOST_API_URL: "http://127.0.0.1:8201" },
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
});
