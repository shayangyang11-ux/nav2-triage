import { defineConfig } from "vite";
export default defineConfig({
  build: {
    target: "es2022",
    outDir: "../src/nav2_triage/interfaces/http/static",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("echarts") || id.includes("zrender")) return "charts";
        },
      },
    },
  },
});
