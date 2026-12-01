import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In `vite dev`, /api/* proxies to the Worker from `pywrangler dev` (port 8787).
// In production the built SPA is served by the same Worker via Static Assets.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://localhost:8787",
    },
  },
});
