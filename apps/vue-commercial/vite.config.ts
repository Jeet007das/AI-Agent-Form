import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

// Two deployable releases from one codebase: release-a → /vue/, release-b → /vue-b/ (UI drift fixture).
export default defineConfig(({ mode }) => {
  const releaseB = mode === "release-b";
  return {
    plugins: [vue()],
    base: releaseB ? "/vue-b/" : "/vue/",
    define: { "import.meta.env.VITE_RELEASE": JSON.stringify(releaseB ? "B" : "A") },
    build: { outDir: releaseB ? "dist-b" : "dist", emptyOutDir: true },
    server: { port: 5174, proxy: { "/host-api": "http://127.0.0.1:8200", "/assistant-api": "http://127.0.0.1:8100" } },
  };
});
