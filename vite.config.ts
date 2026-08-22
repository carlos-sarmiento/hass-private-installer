import { defineConfig } from "vitest/config";

export default defineConfig({
  build: {
    emptyOutDir: true,
    lib: {
      entry: "frontend/src/private-installer-panel.ts",
      formats: ["es"],
      fileName: () => "private-installer.js",
    },
    outDir: "frontend/dist",
    rollupOptions: {
      output: {
        codeSplitting: false,
      },
    },
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
  },
});
