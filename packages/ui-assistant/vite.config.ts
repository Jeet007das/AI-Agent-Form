import { defineConfig } from "vitest/config";

// Library build: one ESM bundle shared by the React, Angular and Vue host apps.
export default defineConfig({
  build: {
    lib: { entry: "src/index.ts", formats: ["es"], fileName: () => "ui-assistant.js" },
    sourcemap: true,
    target: "es2022",
  },
  test: { environment: "jsdom", globals: true, include: ["src/**/*.test.ts"] },
});
