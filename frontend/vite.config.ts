import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwind from "@tailwindcss/vite";
export default defineConfig({
  plugins: [react(), tailwind()],
  server: { port: 5174, strictPort: true, proxy: { "/api": { target: "http://127.0.0.1:8100", ws: true } } },
});
