// @vitest-environment jsdom
//
// BtwDialog: opens from the btw store, asks via nova-api, and renders the
// loading / answer / error states without touching the conversation.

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
import { useBtwStore } from "@/stores/btw-store";
import i18n from "../../i18n";
import { BtwDialog } from "./btw-dialog";

vi.mock("@/lib/nova-api", () => ({
    askBtw: vi.fn(),
}));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const askBtwMock = vi.mocked(novaApi.askBtw);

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
    useBtwStore.getState().close();
});

afterEach(() => {
    cleanup();
    useBtwStore.getState().close();
});

function openDialog() {
    useBtwStore.getState().open("sess-1", "why three attempts?");
    return render(<BtwDialog />);
}

describe("BtwDialog", () => {
    it("shows the loading state while the answer is pending", async () => {
        askBtwMock.mockImplementation(() => new Promise(() => {}));
        openDialog();

        expect(await screen.findByText("Loading…")).toBeTruthy();
        expect(screen.getAllByText("why three attempts?").length).toBeGreaterThan(0);
        expect(askBtwMock).toHaveBeenCalledWith(
            "sess-1",
            "why three attempts?",
        );
    });

    it("renders the answer", async () => {
        askBtwMock.mockResolvedValue("because backoff avoids storms");
        openDialog();

        expect(
            await screen.findByText("because backoff avoids storms"),
        ).toBeTruthy();
    });

    it("renders the backend error detail", async () => {
        askBtwMock.mockRejectedValue(
            new Error("This question could not be answered."),
        );
        openDialog();

        expect(
            await screen.findByText("This question could not be answered."),
        ).toBeTruthy();
    });

    it("closes and clears the store on Close", async () => {
        askBtwMock.mockResolvedValue("an answer");
        openDialog();
        await screen.findByText("an answer");

        const closeButtons = screen.getAllByRole("button", {
            name: "Close",
        });
        fireEvent.click(closeButtons[closeButtons.length - 1]!);

        await waitFor(() =>
            expect(useBtwStore.getState().question).toBeNull(),
        );
        expect(screen.queryByText("an answer")).toBeNull();
    });
});
