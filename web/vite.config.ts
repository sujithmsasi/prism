import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// In dev, the UI runs on Vite (port 5173) and calls the API on port 8000 through this proxy.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
