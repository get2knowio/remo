// ESLint flat config (#204). Deliberately modest: the recommended rule sets of
// @eslint/js, typescript-eslint and eslint-plugin-react-hooks, nothing
// stylistic. `npm run lint` runs this beside `tsc --noEmit`.
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig([
  // Build output and generated artifacts (Principle IV: never hand-edited).
  globalIgnores(["dist/", "coverage/", "playwright-report/", "test-results/", "src/api/generated/"]),
  {
    files: ["**/*.{ts,tsx}"],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat["recommended-latest"],
    ],
  },
]);
