import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In dev, the UI runs on Vite (port 5173) and calls the API through this proxy: port 8000, or PRISM_PORT when the
// API was started on another port (python -m prism serve --port 8010, D73).
const apiPort = process.env.PRISM_PORT || "8000";
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    proxy: { "/api": `http://127.0.0.1:${apiPort}` },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test-setup.ts"],
    // The default 5 s is too short on slow Windows laptops: the longest UI flow takes about 0.6 s on Linux and
    // took 21 s there (D105). A real hang still fails, after 30 s.
    testTimeout: 30_000,
    hookTimeout: 30_000,
  },
});
