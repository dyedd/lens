import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backendTarget =
  process.env.VITE_LENS_DEV_BACKEND ?? "http://127.0.0.1:18080";

export default defineConfig({
  build: {
    outDir: "../backend/app/frontend",
    emptyOutDir: true,
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    // Bound explicitly to IPv4: Vite's default `localhost` resolves to `::1`
    // first on Windows, which leaves the documented 127.0.0.1:3000 unreachable.
    host: "127.0.0.1",
    port: 3000,
    strictPort: true,
    proxy: {
      "/api": backendTarget,
      "/v1": backendTarget,
      "/v1beta": backendTarget,
    },
  },
  plugins: [react(), tailwindcss()],
});
