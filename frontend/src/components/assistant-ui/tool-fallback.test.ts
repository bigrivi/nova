// @vitest-environment jsdom

import { describe, expect, it } from "vitest";

import { getParamSummary } from "./tool-fallback";

describe("getParamSummary", () => {
    it("collapses a multi-line command to its first line", () => {
        const argsText = JSON.stringify({
            command: "cd /repo && python3 - <<'EOF'\nimport x\nprint(1)\nEOF",
        });
        expect(getParamSummary(argsText)).toBe("cd /repo && python3 - <<'EOF'…");
    });

    it("keeps a single-line command unchanged", () => {
        expect(getParamSummary(JSON.stringify({ command: "ls -la" }))).toBe("ls -la");
    });
});
