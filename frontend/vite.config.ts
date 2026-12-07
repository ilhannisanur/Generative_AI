import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = process.env.DEVTEAM_BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: backend, ws: true, changeOrigin: true },
    },
  },
});
