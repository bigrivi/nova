// @vitest-environment jsdom
//
// PrCommentsDialog: opens from the pr-comments store, fetches via nova-api,
// and renders the loading / error / list states without touching the chat.

import {
    cleanup,
    fireEvent,
    render,
    screen,
    waitFor,
} from "@testing-library/react";
import {
    afterEach,
    beforeAll,
    beforeEach,
    describe,
    expect,
    it,
    vi,
} from "vitest";

import * as novaApi from "@/lib/nova-api";
import { usePrCommentsStore } from "@/stores/pr-comments-store";
import type { NovaPrCommentsResult } from "@/types/nova";
import i18n from "../../i18n";
import { PrCommentsDialog } from "./pr-comments-dialog";

vi.mock("@/lib/nova-api", () => ({
    fetchPrComments: vi.fn(),
}));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const fetchPrCommentsMock = vi.mocked(novaApi.fetchPrComments);

beforeAll(async () => {
    await i18n.changeLanguage("en");
    HTMLElement.prototype.hasPointerCapture =
        HTMLElement.prototype.hasPointerCapture ?? (() => false);
    HTMLElement.prototype.setPointerCapture =
        HTMLElement.prototype.setPointerCapture ?? (() => {});
    HTMLElement.prototype.releasePointerCapture =
        HTMLElement.prototype.releasePointerCapture ?? (() => {});
    Element.prototype.scrollIntoView =
        Element.prototype.scrollIntoView ?? (() => {});
});

beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    usePrCommentsStore.getState().close();
});

afterEach(() => {
    cleanup();
    usePrCommentsStore.getState().close();
});

function fixture(
    overrides: Partial<NovaPrCommentsResult> = {},
): NovaPrCommentsResult {
    return {
        number: 42,
        title: "Fix the thing",
        url: "https://example.test/pr/42",
        state: "OPEN",
        comments: [
            {
                author: "alice",
                kind: "review",
                state: "CHANGES_REQUESTED",
                body: "please fix this\nsecond line",
                path: "src/app.ts",
                line: 12,
                url: "https://example.test/pr/42#discussion_r1",
                created_at: "2026-01-01T00:00:00Z",
            },
            {
                author: "bob",
                kind: "comment",
                body: "looks good",
                url: "https://example.test/pr/42#issuecomment-1",
                created_at: "2026-01-02T00:00:00Z",
            },
        ],
        truncated: false,
        review_comments_error: "",
        ...overrides,
    };
}

function openDialog() {
    usePrCommentsStore.getState().open("sess-1");
    return render(<PrCommentsDialog />);
}

describe("PrCommentsDialog", () => {
    it("shows the loading state while the request is pending", async () => {
        fetchPrCommentsMock.mockImplementation(() => new Promise(() => {}));
        openDialog();

        expect(await screen.findByText("Loading…")).toBeTruthy();
        expect(fetchPrCommentsMock).toHaveBeenCalledWith("sess-1");
    });

    it("renders the backend error detail", async () => {
        fetchPrCommentsMock.mockRejectedValue(
            new Error("No PR is open for the current branch."),
        );
        openDialog();

        expect(
            await screen.findByText("No PR is open for the current branch."),
        ).toBeTruthy();
    });

    it("renders title, meta link and comments with path:line and review state", async () => {
        fetchPrCommentsMock.mockResolvedValue(fixture());
        openDialog();

        expect(
            (await screen.findAllByText("PR #42 — Fix the thing")).length,
        ).toBeGreaterThan(0);
        const link = screen.getByRole("link", {
            name: "https://example.test/pr/42",
        });
        expect(link.getAttribute("href")).toBe("https://example.test/pr/42");
        expect(link.getAttribute("target")).toBe("_blank");
        expect(screen.getByText("OPEN")).toBeTruthy();
        expect(
            screen.getByText(
                "alice · review CHANGES_REQUESTED · src/app.ts:12 · 2026-01-01T00:00:00Z",
            ),
        ).toBeTruthy();
        expect(screen.getByText(/please fix this/)).toBeTruthy();
        expect(
            screen.getByText("bob · comment · 2026-01-02T00:00:00Z"),
        ).toBeTruthy();
    });

    it("renders the empty-comments line", async () => {
        fetchPrCommentsMock.mockResolvedValue(fixture({ comments: [] }));
        openDialog();

        expect(await screen.findByText("(no comments yet)")).toBeTruthy();
    });

    it("shows the degraded banner when review comments are unavailable", async () => {
        fetchPrCommentsMock.mockResolvedValue(
            fixture({ review_comments_error: "403 Forbidden" }),
        );
        openDialog();

        expect(
            await screen.findByText(
                "Review comments unavailable: 403 Forbidden",
            ),
        ).toBeTruthy();
    });

    it("shows the truncation note at the end", async () => {
        fetchPrCommentsMock.mockResolvedValue(fixture({ truncated: true }));
        openDialog();

        expect(
            await screen.findByText("Showing only the first comments (truncated)."),
        ).toBeTruthy();
    });

    it("closes and clears the store on Close", async () => {
        fetchPrCommentsMock.mockResolvedValue(fixture());
        openDialog();
        await screen.findAllByText("PR #42 — Fix the thing");

        const closeButtons = screen.getAllByRole("button", { name: "Close" });
        fireEvent.click(closeButtons[closeButtons.length - 1]!);

        await waitFor(() =>
            expect(usePrCommentsStore.getState().sessionId).toBeNull(),
        );
        expect(screen.queryAllByText("PR #42 — Fix the thing")).toEqual([]);
    });
});
