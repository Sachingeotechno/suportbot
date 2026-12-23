import { defineConfig } from "vite";

// Library mode: one self-contained IIFE, dist/widget.js (design §3: < 50 KB).
export default defineConfig({
  publicDir: "public",
  build: {
    lib: { entry: "src/main.ts", name: "SupportBotWidget", formats: ["iife"], fileName: () => "widget.js" },
    target: "es2020",
    minify: "esbuild",
    copyPublicDir: true,
  },
});
