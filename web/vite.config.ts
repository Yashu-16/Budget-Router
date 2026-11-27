import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.ROUTER_URL ?? "http://localhost:8080";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/admin/api": { target: api, changeOrigin: true },
      "/v1": { target: api, changeOrigin: true },
      "/healthz": { target: api, changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 900 },
});
