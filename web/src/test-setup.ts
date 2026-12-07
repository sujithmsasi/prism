// Vitest setup for every UI test file (vite.config.ts > test.setupFiles).
// findBy* and waitFor give up after 1 s by default. On a slow Windows laptop the UI tests ran about 30 times
// slower than on Linux, so give async queries room; a real failure still shows, just later (D105).
import { configure } from "@testing-library/dom";

configure({ asyncUtilTimeout: 5_000 });
