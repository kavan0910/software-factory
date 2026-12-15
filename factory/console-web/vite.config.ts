import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built into the Python package, so `factory console` works straight after a clone (no Node needed to run it).
export default defineConfig({
  plugins: [react()],
  base: "/console/", // the landing page is served at / by the same server (one app, one port)
  build: { outDir: "../src/swfactory/console/static", emptyOutDir: true },
  server: { port: 5173, proxy: { "/api": process.env.FACTORY_API ?? "http://127.0.0.1:8787" } },
});
