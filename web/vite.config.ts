import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev: the API runs on 127.0.0.1:8000; Vite proxies /api so cookies stay same-origin.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
  },
  build: { outDir: "dist", sourcemap: false },
  test: { environment: "node", include: ["src/**/*.test.ts", "src/**/*.test.tsx"] },
});
