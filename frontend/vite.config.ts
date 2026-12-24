// eslint-disable-next-line @typescript-eslint/triple-slash-reference -- Vitest's documented way to type the `test` key in a Vite config.
/// <reference types="vitest/config" />
import { coverageConfigDefaults, defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react()],
  // Vitest unit/component layer (jsdom). Fast, backend-free coverage of store
  // logic, key mapping, and the reconnect state machine — complements the
  // Playwright e2e suite (frontend/tests/e2e), which needs a live backend. See
  // docs/web-session-interface.md.
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
    // Terminal CSS imports (xterm.css) aren't relevant to logic tests.
    css: false,
    coverage: {
      // Generated declarations carry no logic of their own; counting them
      // would skew coverage on files nobody hand-writes or hand-tests.
      exclude: [...coverageConfigDefaults.exclude, "src/api/generated/**"],
    },
  },
  build: {
    outDir: "dist",
    // Never inline fonts as `data:` URLs. The web service ships a strict CSP
    // (`default-src 'self'`, no `data:`), so every font must load as a
    // same-origin file. Vite's default inlines assets under 4KB, which turned
    // small @fontsource woff2 subsets into `data:font/woff2` @font-face srcs
    // the browser then refused. Non-font assets keep the default size-based
    // behavior (return undefined -> fall back to Vite's default logic).
    assetsInlineLimit: (filePath) =>
      /\.(woff2?|ttf|otf|eot)$/i.test(filePath) ? false : undefined,
  },
});
