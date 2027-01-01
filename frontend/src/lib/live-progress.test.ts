import { describe, expect, it } from "vitest";

import { formatLiveElapsed, liveElapsedMs } from "./live-progress";

describe("formatLiveElapsed", () => {
    it("mirrors the completed-header buckets", () => {
        expect(formatLiveElapsed(396)).toBe("396ms");
        expect(formatLiveElapsed(4600)).toBe("4.6s");
        expect(formatLiveElapsed(100_000)).toBe("1m 40s");
    });
});

describe("liveElapsedMs", () => {
    const now = Date.parse("2027-01-01T00:00:00Z");

    it("diffs a Date createdAt against now", () => {
        expect(liveElapsedMs(new Date(now - 4600), now)).toBe(4600);
    });

    it("returns null for missing, future, or absurd createdAt", () => {
        expect(liveElapsedMs(undefined, now)).toBeNull();
        expect(liveElapsedMs(null, now)).toBeNull();
        expect(liveElapsedMs(new Date(now + 1000), now)).toBeNull();
        expect(liveElapsedMs(new Date(0), now)).toBeNull();
        expect(liveElapsedMs("not a date", now)).toBeNull();
    });
});
