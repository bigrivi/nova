import { describe, expect, it } from "vitest";

import {
    completionNotifyMode,
    findCompletedThreadIds,
    shouldNotifyCompletion,
} from "./completion-notifications";

describe("findCompletedThreadIds", () => {
    it("reports threads that flipped true -> false", () => {
        expect(
            findCompletedThreadIds({ a: true, b: true }, { b: true }),
        ).toEqual(["a"]);
    });

    it("reports nothing when a thread starts or when nothing changes", () => {
        expect(findCompletedThreadIds({}, { a: true })).toEqual([]);
        expect(findCompletedThreadIds({ a: true }, { a: true })).toEqual([]);
        expect(findCompletedThreadIds({}, {})).toEqual([]);
    });

    it("reports every thread that stopped at once", () => {
        expect(findCompletedThreadIds({ a: true, b: true }, {})).toEqual([
            "a",
            "b",
        ]);
    });
});

describe("shouldNotifyCompletion", () => {
    it("stays quiet only while the page is visible and focused", () => {
        expect(shouldNotifyCompletion({ visible: true, focused: true })).toBe(
            false,
        );
        expect(shouldNotifyCompletion({ visible: true, focused: false })).toBe(
            true,
        );
        expect(shouldNotifyCompletion({ visible: false, focused: true })).toBe(
            true,
        );
        expect(shouldNotifyCompletion({ visible: false, focused: false })).toBe(
            true,
        );
    });
});

describe("completionNotifyMode", () => {
    it("uses a real notification only when permission is granted", () => {
        expect(completionNotifyMode("granted")).toBe("notification");
        expect(completionNotifyMode("default")).toBe("title-flash");
        expect(completionNotifyMode("denied")).toBe("title-flash");
        expect(completionNotifyMode(undefined)).toBe("title-flash");
    });
});
