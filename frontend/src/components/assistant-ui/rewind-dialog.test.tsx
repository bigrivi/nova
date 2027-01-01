// @vitest-environment jsdom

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
import { useNoticeStore } from "@/stores/notice-store";
import { useRewindStore } from "@/stores/rewind-store";
import type { NovaCheckpoint } from "@/types/nova";
import i18n from "../../i18n";
import { RewindDialog } from "./rewind-dialog";

vi.mock("@/lib/nova-api", () => ({
    listCheckpoints: vi.fn(),
    restoreCheckpoint: vi.fn(),
}));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const listMock = vi.mocked(novaApi.listCheckpoints);
const restoreMock = vi.mocked(novaApi.restoreCheckpoint);

const CHECKPOINT: NovaCheckpoint = {
    checkpoint_id: "msg-1",
    label: "edited files",
    created_at: 1_700_000_000_000,
    files: ["src/app.ts"],
    skipped: 0,
};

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
    useRewindStore.getState().close();
    useNoticeStore.setState({ message: null });
});

afterEach(() => {
    cleanup();
    useRewindStore.getState().close();
});

function openDialog(onRestored?: () => void) {
    useRewindStore.getState().open("sess-1", "msg-1");
    return render(<RewindDialog onRestored={onRestored} />);
}

describe("RewindDialog", () => {
    it("says there is no checkpoint and hides the actions", async () => {
        listMock.mockResolvedValue([]);
        openDialog();

        expect(
            await screen.findByText(
                "No file changes were recorded for this message.",
            ),
        ).toBeTruthy();
        expect(
            screen.queryByRole("button", {
                name: "Restore files & rewind",
            }),
        ).toBeNull();
    });

    it("falls back to the turn label when the local message id differs", async () => {
        listMock.mockResolvedValue([CHECKPOINT]);
        useRewindStore.getState().open("sess-1", "local-random-id", "edited files");
        render(<RewindDialog />);

        expect(await screen.findByText("src/app.ts")).toBeTruthy();
    });

    it("restores files and rewinds by default", async () => {
        listMock.mockResolvedValue([CHECKPOINT]);
        restoreMock.mockResolvedValue({
            restored: ["src/app.ts"],
            deleted: [],
            skipped: [],
            dropped_messages: 2,
            chat_truncated: true,
        });
        const onRestored = vi.fn();
        openDialog(onRestored);

        expect(await screen.findByText("src/app.ts")).toBeTruthy();
        fireEvent.click(
            screen.getByRole("button", { name: "Restore files & rewind" }),
        );

        await waitFor(() =>
            expect(restoreMock).toHaveBeenCalledWith("sess-1", "msg-1", {
                force: false,
                keepChat: false,
            }),
        );
        await waitFor(() => expect(onRestored).toHaveBeenCalled());
        expect(useNoticeStore.getState().message).toContain("dropped 2");
        expect(useRewindStore.getState().sessionId).toBeNull();
    });

    it("restores files only with keepChat and honors force", async () => {
        listMock.mockResolvedValue([CHECKPOINT]);
        restoreMock.mockResolvedValue({
            restored: ["src/app.ts"],
            deleted: [],
            skipped: [],
            dropped_messages: 0,
            chat_truncated: false,
        });
        openDialog();

        await screen.findByText("src/app.ts");
        fireEvent.click(
            screen.getByLabelText(
                "Also overwrite files changed after this point",
            ),
        );
        fireEvent.click(
            screen.getByRole("button", { name: "Restore files only" }),
        );

        await waitFor(() =>
            expect(restoreMock).toHaveBeenCalledWith("sess-1", "msg-1", {
                force: true,
                keepChat: true,
            }),
        );
    });

    it("renders the busy message on a 409 conflict", async () => {
        listMock.mockResolvedValue([CHECKPOINT]);
        const error = Object.assign(new Error("session busy"), {
            status: 409,
        });
        restoreMock.mockRejectedValue(error);
        openDialog();

        await screen.findByText("src/app.ts");
        fireEvent.click(
            screen.getByRole("button", { name: "Restore files & rewind" }),
        );

        expect(
            await screen.findByText(/still running in this session/),
        ).toBeTruthy();
        expect(useRewindStore.getState().sessionId).toBe("sess-1");
    });
});
