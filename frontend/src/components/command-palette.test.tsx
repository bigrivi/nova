// @vitest-environment jsdom
//
// CommandPalette: Cmd/Ctrl+K opens and closes it, typing filters sessions
// and actions, arrow keys + Enter (or a click) runs the highlighted entry.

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

import i18n from "../i18n";
import { searchSessions } from "@/lib/nova-api";
import { CommandPalette, type CommandPaletteProps } from "./command-palette";

vi.mock("@/lib/nova-api", () => ({
    searchSessions: vi.fn(async () => []),
}));

const searchSessionsMock = vi.mocked(searchSessions);

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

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
    searchSessionsMock.mockReset();
    searchSessionsMock.mockResolvedValue([]);
});

afterEach(() => {
    cleanup();
});

function renderPalette(
    overrides: Partial<CommandPaletteProps> = {},
): CommandPaletteProps {
    const props: CommandPaletteProps = {
        threads: [
            { id: "sess-1", title: "Fix the parser" },
            { id: "sess-2", title: "Weekend plans" },
        ],
        onSelectThread: vi.fn(),
        onNewThread: vi.fn(),
        onOpenSettings: vi.fn(),
        onToggleTheme: vi.fn(),
        onOpenShortcuts: vi.fn(),
        onFocusComposer: vi.fn(),
        ...overrides,
    };
    render(<CommandPalette {...props} />);
    return props;
}

function pressPaletteShortcut(): void {
    fireEvent.keyDown(window, { key: "k", metaKey: true });
}

async function openPalette(
    overrides: Partial<CommandPaletteProps> = {},
): Promise<CommandPaletteProps> {
    const props = renderPalette(overrides);
    pressPaletteShortcut();
    await screen.findByPlaceholderText("Search sessions and actions…");
    return props;
}

describe("CommandPalette", () => {
    it("opens on Cmd+K and closes on a second Cmd+K, returning focus", async () => {
        const props = await openPalette();
        expect(screen.getByText("Fix the parser")).toBeTruthy();

        pressPaletteShortcut();
        await waitFor(() =>
            expect(
                screen.queryByPlaceholderText("Search sessions and actions…"),
            ).toBeNull(),
        );
        expect(props.onFocusComposer).toHaveBeenCalled();
    });

    it("runs the highlighted session with arrows + Enter", async () => {
        const props = await openPalette();
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "parser" } });
        await waitFor(() =>
            expect(screen.getByText("Fix the parser")).toBeTruthy(),
        );

        fireEvent.keyDown(input, { key: "Enter" });
        expect(props.onSelectThread).toHaveBeenCalledWith("sess-1");
        await waitFor(() =>
            expect(
                screen.queryByPlaceholderText("Search sessions and actions…"),
            ).toBeNull(),
        );
    });

    it("runs an action on click (open settings section)", async () => {
        const props = await openPalette();
        fireEvent.click(screen.getByText("Memory"));
        expect(props.onOpenSettings).toHaveBeenCalledWith("memory");
    });

    it("runs new-session and toggle-theme actions", async () => {
        const props = await openPalette();
        fireEvent.click(screen.getByText("New session"));
        expect(props.onNewThread).toHaveBeenCalledTimes(1);

        await openPaletteSecond(props);
    });

    it("runs the keyboard-shortcuts action", async () => {
        const props = await openPalette();
        fireEvent.click(screen.getByText("Keyboard shortcuts"));
        expect(props.onOpenShortcuts).toHaveBeenCalledTimes(1);
        await waitFor(() =>
            expect(
                screen.queryByPlaceholderText("Search sessions and actions…"),
            ).toBeNull(),
        );
    });

    it("opens on the nova:open-command-palette event", async () => {
        renderPalette();
        window.dispatchEvent(new Event("nova:open-command-palette"));
        expect(
            await screen.findByPlaceholderText("Search sessions and actions…"),
        ).toBeTruthy();
    });

    it("shows project name as session meta, else the date bucket", async () => {
        await openPalette({
            threads: [
                {
                    id: "sess-1",
                    title: "Fix the parser",
                    updated_at: 0,
                    project_id: "proj-1",
                },
                {
                    id: "sess-2",
                    title: "Weekend plans",
                    updated_at: 0,
                    project_id: null,
                },
            ],
            projects: [
                {
                    id: "proj-1",
                    name: "AlphaProject",
                    path: "/code/alpha",
                    created_at: 0,
                    updated_at: 0,
                },
            ],
        });
        expect(screen.getByText("AlphaProject")).toBeTruthy();
        expect(screen.getByText("Older")).toBeTruthy();
    });

    it("matches a session by its project name", async () => {
        await openPalette({
            threads: [
                {
                    id: "sess-1",
                    title: "Fix the parser",
                    updated_at: 0,
                    project_id: "proj-1",
                },
                {
                    id: "sess-2",
                    title: "Weekend plans",
                    updated_at: 0,
                    project_id: null,
                },
            ],
            projects: [
                {
                    id: "proj-1",
                    name: "AlphaProject",
                    path: "/code/alpha",
                    created_at: 0,
                    updated_at: 0,
                },
            ],
        });
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "AlphaProject" } });
        await waitFor(() =>
            expect(screen.getByText("Fix the parser")).toBeTruthy(),
        );
        expect(screen.queryByText("Weekend plans")).toBeNull();
    });

    it("merges backend full-text hits (snippet meta, deduped by session)", async () => {
        searchSessionsMock.mockResolvedValue([
            {
                session_id: "sess-1",
                title: "Fix the parser",
                updated_at: 0,
                snippet: "…the parser rollout plan…",
            },
            {
                session_id: "sess-2",
                title: "Weekend plans",
                updated_at: 0,
                snippet: "…parser talk at lunch…",
            },
        ]);
        const props = await openPalette();
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "parser" } });

        // Backend hits arrive after the 250ms debounce; sess-1 was already a
        // local title match, so it must render exactly once (backend row).
        expect(
            await screen.findByText("…the parser rollout plan…"),
        ).toBeTruthy();
        expect(screen.getByText("…parser talk at lunch…")).toBeTruthy();
        expect(screen.getAllByText("Fix the parser")).toHaveLength(1);
        expect(screen.getAllByText("Weekend plans")).toHaveLength(1);
        expect(searchSessionsMock).toHaveBeenCalledWith("parser");

        fireEvent.click(screen.getByText("Weekend plans"));
        expect(props.onSelectThread).toHaveBeenCalledWith("sess-2");
    });

    it("falls back to local-only results when backend search rejects", async () => {
        searchSessionsMock.mockRejectedValue(new Error("offline"));
        await openPalette();
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "parser" } });
        await waitFor(() =>
            expect(screen.getByText("Fix the parser")).toBeTruthy(),
        );
        // Give the debounced rejection a chance to land; local row stays.
        await waitFor(() =>
            expect(searchSessionsMock).toHaveBeenCalledWith("parser"),
        );
        expect(screen.getByText("Fix the parser")).toBeTruthy();
        expect(screen.queryByText("Weekend plans")).toBeNull();
    });

    it("does not call backend search for a single-character query", async () => {
        await openPalette();
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "p" } });
        await new Promise((resolve) => setTimeout(resolve, 350));
        expect(searchSessionsMock).not.toHaveBeenCalled();
    });

    it("shows the empty state when nothing matches", async () => {
        await openPalette();
        const input = screen.getByPlaceholderText(
            "Search sessions and actions…",
        ) as HTMLInputElement;
        fireEvent.change(input, { target: { value: "zzz-no-match" } });
        expect(await screen.findByText("No results")).toBeTruthy();
    });
});

async function openPaletteSecond(props: CommandPaletteProps): Promise<void> {
    pressPaletteShortcut();
    await screen.findByPlaceholderText("Search sessions and actions…");
    fireEvent.click(screen.getByText("Toggle appearance"));
    expect(props.onToggleTheme).toHaveBeenCalledTimes(1);
}
