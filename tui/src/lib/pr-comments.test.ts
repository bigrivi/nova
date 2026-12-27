import { afterEach, describe, expect, test } from "bun:test";
import type { NovaPrCommentsResult } from "../api/types.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore } from "../stores/screen-store.ts";
import {
    formatPrComments,
    formatPrTitle,
    prCommentsOpenSession,
} from "./pr-comments.ts";

function fixture(
    overrides: Partial<NovaPrCommentsResult> = {},
): NovaPrCommentsResult {
    return {
        number: 42,
        title: "Fix the thing",
        url: "https://github.com/owner/repo/pull/42",
        state: "OPEN",
        comments: [
            {
                author: "linereviewer",
                kind: "comment",
                body: "at this line\nsecond line",
                path: "src/a.py",
                line: 12,
                url: "https://example.com/1",
                created_at: "2026-01-01T00:00:00Z",
            },
            {
                author: "reviewer",
                kind: "review",
                state: "APPROVED",
                body: "looks good",
                url: "https://example.com/2",
                created_at: "2026-01-02T00:00:00Z",
            },
        ],
        truncated: false,
        review_comments_error: "",
        ...overrides,
    };
}

afterEach(() => {
    useChatStore.setState({ sessionId: null });
    useScreenStore.getState().close();
});

describe("prCommentsOpenSession", () => {
    test("asks for a session when none is open", () => {
        expect(prCommentsOpenSession({ sessionId: null })).toBe(
            "No open session",
        );
        expect(useScreenStore.getState().current).toBeNull();
    });

    test("opens the pr-comments screen for the open session", () => {
        const notice = prCommentsOpenSession({ sessionId: "s1" });
        expect(notice).toBe("");
        expect(useScreenStore.getState().current?.kind).toBe("pr-comments");
    });
});

describe("formatPrComments", () => {
    test("renders headers with location and multi-line bodies", () => {
        expect(formatPrComments(fixture())).toEqual([
            "linereviewer · comment · src/a.py:12 · 2026-01-01T00:00:00Z",
            "at this line",
            "second line",
            "",
            "reviewer · review APPROVED · 2026-01-02T00:00:00Z",
            "looks good",
        ]);
    });

    test("says so when there are no comments yet", () => {
        expect(formatPrComments(fixture({ comments: [] }))).toEqual([
            "(no comments yet)",
        ]);
    });

    test("titles the screen with number and title", () => {
        expect(formatPrTitle(fixture())).toBe("PR #42 — Fix the thing");
    });
});
