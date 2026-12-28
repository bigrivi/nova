// @vitest-environment jsdom
//
// ChangesDialog: opens from the changes store, fetches status/diff via
// nova-api, and renders loading / list+diff / empty / error states.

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
import { useChangesStore } from "@/stores/changes-store";
import type { NovaGitStatus } from "@/types/nova";
import i18n from "../../i18n";
import { ChangesDialog } from "./changes-dialog";

vi.mock("@/lib/nova-api", () => ({
    getGitStatus: vi.fn(),
    getGitDiff: vi.fn(),
}));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const getGitStatusMock = vi.mocked(novaApi.getGitStatus);
const getGitDiffMock = vi.mocked(novaApi.getGitDiff);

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
    useChangesStore.getState().close();
});

afterEach(() => {
    cleanup();
    useChangesStore.getState().close();
});

const STATUS: NovaGitStatus = {
    branch: "main",
    ahead: 0,
    behind: 0,
    files: [
        { path: "src/app.ts", status: "M", staged: false },
        { path: "src/new.ts", status: "A", staged: true },
    ],
};

function openDialog() {
    useChangesStore.getState().open("sess-1");
    return render(<ChangesDialog />);
}

describe("ChangesDialog", () => {
    it("shows the loading state while status is pending", async () => {
        getGitStatusMock.mockImplementation(() => new Promise(() => {}));
        openDialog();

        expect(await screen.findByText("Loading…")).toBeTruthy();
        expect(getGitStatusMock).toHaveBeenCalledWith("sess-1");
    });

    it("renders the backend error detail", async () => {
        getGitStatusMock.mockRejectedValue(
            new Error("/ws is not a git repository"),
        );
        openDialog();

        expect(
            await screen.findByText("/ws is not a git repository"),
        ).toBeTruthy();
    });

    it("renders the clean working-tree empty state", async () => {
        getGitStatusMock.mockResolvedValue({ ...STATUS, files: [] });
        openDialog();

        expect(await screen.findByText("Working tree clean")).toBeTruthy();
        expect(getGitDiffMock).not.toHaveBeenCalled();
    });

    it("lists files, loads the first diff, and colours lines by prefix", async () => {
        getGitStatusMock.mockResolvedValue(STATUS);
        getGitDiffMock.mockImplementation(async (_sessionId, path) =>
            path === "src/new.ts"
                ? { diff: "+new line\n", truncated: false }
                : {
                      diff: "@@ -1 +1 @@\n-old\n+new\n same\n",
                      truncated: false,
                  },
        );
        openDialog();

        expect(await screen.findByText("main")).toBeTruthy();
        expect(screen.getByText("src/app.ts")).toBeTruthy();
        expect(screen.getByText("src/new.ts")).toBeTruthy();
        expect(await screen.findByText("@@ -1 +1 @@")).toBeTruthy();
        expect(getGitDiffMock).toHaveBeenCalledWith("sess-1", "src/app.ts");
        expect(screen.getByText("-old").className).toContain("text-red-");
        expect(screen.getByText("+new").className).toContain("text-green-");
        expect(screen.getByText("@@ -1 +1 @@").className).toContain(
            "text-slate-",
        );
    });

    it("fetches the clicked file's diff", async () => {
        getGitStatusMock.mockResolvedValue(STATUS);
        getGitDiffMock.mockImplementation(async (_sessionId, path) =>
            path === "src/new.ts"
                ? { diff: "+new line\n", truncated: false }
                : { diff: "+old line\n", truncated: false },
        );
        openDialog();
        await screen.findByText("+old line");

        fireEvent.click(screen.getByText("src/new.ts"));

        expect(await screen.findByText("+new line")).toBeTruthy();
        expect(getGitDiffMock).toHaveBeenCalledWith("sess-1", "src/new.ts");
    });

    it("shows the truncation note when the diff is truncated", async () => {
        getGitStatusMock.mockResolvedValue(STATUS);
        getGitDiffMock.mockResolvedValue({ diff: "+x\n", truncated: true });
        openDialog();

        expect(
            await screen.findByText("Diff truncated by the server."),
        ).toBeTruthy();
    });

    it("closes and clears the store on Close", async () => {
        getGitStatusMock.mockResolvedValue({ ...STATUS, files: [] });
        openDialog();
        await screen.findByText("Working tree clean");

        const closeButtons = screen.getAllByRole("button", { name: "Close" });
        fireEvent.click(closeButtons[closeButtons.length - 1]!);

        await waitFor(() =>
            expect(useChangesStore.getState().sessionId).toBeNull(),
        );
        expect(screen.queryByText("Working tree clean")).toBeNull();
    });
});
