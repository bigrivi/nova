// @vitest-environment jsdom
//
// Prism language loading: aliases map to grammar names, known grammars load on
// demand (including dependent ones like tsx), and unknown languages stay null.

import { describe, expect, it } from "vitest";
import Prism from "prismjs";

import {
    loadPrismLanguage,
    normalizePrismLanguage,
} from "./prism-languages";

describe("prism-languages", () => {
    it("normalizes aliases and fence info strings", () => {
        expect(normalizePrismLanguage("language-js")).toBe("javascript");
        expect(normalizePrismLanguage("sh")).toBe("bash");
        expect(normalizePrismLanguage("python {1,2}")).toBe("python");
        expect(normalizePrismLanguage(undefined)).toBeNull();
        expect(normalizePrismLanguage(" ")).toBeNull();
    });

    it("loads grammars on demand, including tsx dependencies", async () => {
        expect(await loadPrismLanguage("py")).toBe(true);
        expect(Prism.languages.python).toBeDefined();

        expect(await loadPrismLanguage("tsx")).toBe(true);
        expect(Prism.languages.typescript).toBeDefined();
        expect(Prism.languages.jsx).toBeDefined();
        expect(Prism.languages.tsx).toBeDefined();
    });

    it("returns false for unknown languages", async () => {
        expect(await loadPrismLanguage("not-a-prism-language")).toBe(false);
    });
});
