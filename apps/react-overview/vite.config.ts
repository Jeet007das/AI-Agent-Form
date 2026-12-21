import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Two deployable releases from one codebase: release-a → /react/, release-b → /react-b/ (UI drift fixture).
export default defineConfig(({ mode }) => {
  const releaseB = mode === "release-b";
  return {
    plugins: [react()],
    base: releaseB ? "/react-b/" : "/react/",
    define: { "import.meta.env.VITE_RELEASE": JSON.stringify(releaseB ? "B" : "A") },
    build: { outDir: releaseB ? "dist-b" : "dist", emptyOutDir: true },
    server: {
      port: 5173,
      proxy: { "/host-api": "http://127.0.0.1:8200", "/assistant-api": "http://127.0.0.1:8100" },
    },
  };
});
