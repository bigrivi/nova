import { describe, expect, it } from "vitest";

import {
    checkpointFileCount,
    checkpointFilePaths,
    checkpointSkippedCount,
} from "./rewind";

describe("rewind helpers", () => {
    it("accepts a count or a path list", () => {
        expect(checkpointFileCount({ files: 3 })).toBe(3);
        expect(checkpointFileCount({ files: ["a.ts", "b.ts"] })).toBe(2);
        expect(checkpointFilePaths({ files: 3 })).toEqual([]);
        expect(checkpointFilePaths({ files: ["a.ts"] })).toEqual(["a.ts"]);
        expect(checkpointSkippedCount({ skipped: 2 })).toBe(2);
        expect(checkpointSkippedCount({ skipped: ["a.ts"] })).toBe(1);
    });
});
