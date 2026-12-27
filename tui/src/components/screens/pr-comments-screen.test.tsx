import { afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";
import type { NovaPrCommentsResult } from "../../api/types.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

// Stub only the fetch call: the screen loads on mount, and a render test
// must not reach for a backend that is not there.
let next: () => Promise<NovaPrCommentsResult> = () =>
    Promise.reject(new Error("unset"));
const gitApi = await import("../../api/git.ts");
mock.module("../../api/git.ts", () => ({
    ...gitApi,
    fetchPrComments: () => next(),
}));

const { testRender } = await import("@opentui/react/test-utils");
const { PrCommentsScreen } = await import("./PrCommentsScreen.tsx");
const { useChatStore } = await import("../../stores/chat-store.ts");
const { useScreenStore } = await import("../../stores/screen-store.ts");

function fixture(): NovaPrCommentsResult {
    return {
        number: 42,
        title: "Fix the thing",
        url: "https://github.com/owner/repo/pull/42",
        state: "OPEN",
        comments: [
            {
                author: "linereviewer",
                kind: "comment",
                body: "at this line",
                path: "src/a.py",
                line: 12,
                url: "https://example.com/1",
                created_at: "2026-01-01T00:00:00Z",
            },
        ],
        truncated: false,
        review_comments_error: "",
    };
}

async function renderFrame(): Promise<string> {
    useChatStore.setState({ sessionId: "s1" });
    const setup = await testRender(<PrCommentsScreen />, {
        width: 100,
        height: 24,
    });
    for (let pass = 0; pass < 4; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 40));
    }
    const frame = setup.captureCharFrame();
    setup.renderer.destroy();
    return frame;
}

afterEach(() => {
    useChatStore.setState({ sessionId: null });
    useScreenStore.getState().close();
});

test("shows a loading line while the fetch is pending", async () => {
    next = () => new Promise<NovaPrCommentsResult>(() => {});
    const frame = await renderFrame();
    expect(frame).toContain("Loading PR comments...");
});

test("shows the server error when the fetch fails", async () => {
    next = () => Promise.reject(new Error("no pull request found"));
    const frame = await renderFrame();
    expect(frame).toContain("no pull request found");
});

test("renders the PR title and its comments", async () => {
    next = () => Promise.resolve(fixture());
    const frame = await renderFrame();
    expect(frame).toContain("PR #42 — Fix the thing");
    expect(frame).toContain("src/a.py:12");
    expect(frame).toContain("at this line");
});
