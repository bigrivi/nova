// @vitest-environment jsdom
//
// The thread row's "more actions" menu carries Export next to rename/pin/
// delete; selecting it downloads the whole chat through nova-api.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "../../i18n";
import type {
    NovaProject,
    NovaSessionSummary,
    NovaThreadSummary,
} from "../../types/nova";
import { ThreadSidebar, type SidebarDispatch } from "./thread-sidebar";

const downloadSessionExport = vi.hoisted(() => vi.fn(async () => "my-chat.md"));
const listSessions = vi.hoisted(() =>
    vi.fn(async (): Promise<NovaSessionSummary[]> => []),
);

vi.mock("@/lib/nova-api", () => ({ downloadSessionExport, listSessions }));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const thread: NovaThreadSummary = {
    id: "ses_123456789",
    title: "My Chat",
    status: "regular",
    workspace_dir: null,
    pinned: false,
    updated_at: Date.now(),
    project_id: null,
    agent_key: "main",
};

function dispatch(): SidebarDispatch {
    const noop = () => {};
    return {
        collapseSidebar: noop,
        collapseSidebarOnNarrowViewport: noop,
        newThread: noop,
        selectThread: noop,
        renameThread: noop,
        pinThread: noop,
        archiveThread: noop,
        moveThread: noop,
        deleteThread: noop,
        createProject: async () => null,
        newThreadInProject: noop,
        renameProject: noop,
        deleteProject: noop,
        openSettings: noop,
        openCommandPalette: noop,
    };
}

beforeAll(async () => {
    await i18n.changeLanguage("en");
    // jsdom lacks the pointer-capture/observer APIs Radix reaches for.
    HTMLElement.prototype.hasPointerCapture =
        HTMLElement.prototype.hasPointerCapture ?? (() => false);
    HTMLElement.prototype.setPointerCapture =
        HTMLElement.prototype.setPointerCapture ?? (() => {});
    HTMLElement.prototype.releasePointerCapture =
        HTMLElement.prototype.releasePointerCapture ?? (() => {});
    Element.prototype.scrollIntoView = Element.prototype.scrollIntoView ?? (() => {});
    vi.stubGlobal(
        "ResizeObserver",
        class {
            observe() {}
            unobserve() {}
            disconnect() {}
        },
    );
});

beforeEach(() => {
    cleanup();
    downloadSessionExport.mockClear();
    listSessions.mockReset().mockResolvedValue([]);
});

afterEach(() => {
    cleanup();
});

async function openRowMenu() {
    render(
        <ThreadSidebar
            threads={[thread]}
            projects={[]}
            activeThreadId={thread.id}
            appVersion={null}
            dispatch={dispatch()}
        />,
    );
    fireEvent.pointerDown(
        screen.getByRole("button", { name: "More actions" }),
    );
}

describe("ThreadSidebar export action", () => {
    it("offers Export Markdown and downloads markdown on select", async () => {
        await openRowMenu();

        expect(screen.queryByText("Export chat")).toBeNull();
        fireEvent.click(await screen.findByText("Export Markdown"));

        expect(downloadSessionExport).toHaveBeenCalledWith(
            "ses_123456789",
            "md",
        );
    });

    it("offers Export JSONL and downloads JSONL on select", async () => {
        await openRowMenu();

        fireEvent.click(await screen.findByText("Export JSONL"));

        expect(downloadSessionExport).toHaveBeenCalledWith(
            "ses_123456789",
            "jsonl",
        );
    });
});

function manyThreads(prefix: string, overrides: Partial<NovaThreadSummary>) {
    return Array.from({ length: 21 }, (_, index) => ({
        ...thread,
        id: `${prefix}_${index + 1}`,
        title: `${prefix} ${index + 1}`,
        ...overrides,
    }));
}

function renderSidebar(
    threads: NovaThreadSummary[],
    projects: NovaProject[],
) {
    return render(
        <ThreadSidebar
            threads={threads}
            projects={projects}
            appVersion={null}
            dispatch={dispatch()}
        />,
    );
}

describe("ThreadSidebar search button", () => {
    it("opens the command palette via dispatch and shows no own overlay", () => {
        const openCommandPalette = vi.fn();
        render(
            <ThreadSidebar
                threads={[thread]}
                projects={[]}
                appVersion={null}
                dispatch={{ ...dispatch(), openCommandPalette }}
            />,
        );

        fireEvent.click(screen.getByTitle("Search (⌘K / Ctrl+K)"));
        expect(openCommandPalette).toHaveBeenCalledTimes(1);
        expect(screen.queryByPlaceholderText("Search chats…")).toBeNull();

        fireEvent.keyDown(window, { key: "k", metaKey: true });
        expect(screen.queryByPlaceholderText("Search chats…")).toBeNull();
    });
});

describe("ThreadSidebar paging", () => {
    it("shows PAGE_SIZE pinned rows, then reveals more on click", () => {
        renderSidebar(manyThreads("Pinned", { pinned: true }), []);

        expect(screen.getByText("Pinned 20")).toBeTruthy();
        expect(screen.queryByText("Pinned 21")).toBeNull();
        fireEvent.click(screen.getByRole("button", { name: "Show 1 more" }));

        expect(screen.getByText("Pinned 21")).toBeTruthy();
        expect(screen.queryByText("Show 1 more")).toBeNull();
    });

    it("shows PAGE_SIZE project rows, then reveals more on click", () => {
        const project: NovaProject = {
            id: "proj_1",
            name: "Alpha",
            path: "/code/alpha",
            created_at: Date.now(),
            updated_at: Date.now(),
        };
        renderSidebar(
            manyThreads("Project", { project_id: "proj_1" }),
            [project],
        );

        expect(screen.getByText("Project 20")).toBeTruthy();
        expect(screen.queryByText("Project 21")).toBeNull();
        fireEvent.click(screen.getByRole("button", { name: "Show 1 more" }));

        expect(screen.getByText("Project 21")).toBeTruthy();
        expect(screen.queryByText("Show 1 more")).toBeNull();
    });
});

describe("ThreadSidebar archive actions", () => {
    it("calls archiveThread from the row menu", async () => {
        const archiveThread = vi.fn();
        render(
            <ThreadSidebar
                threads={[thread]}
                projects={[]}
                activeThreadId={thread.id}
                appVersion={null}
                dispatch={{ ...dispatch(), archiveThread }}
            />,
        );
        fireEvent.pointerDown(
            screen.getByRole("button", { name: "More actions" }),
        );
        fireEvent.click(await screen.findByText("Archive"));

        expect(archiveThread).toHaveBeenCalledWith(thread.id, true);
    });

    it("loads archived chats on expand and unarchives on row click", async () => {
        const archivedSession: NovaSessionSummary = {
            id: "ses_old",
            title: "Old Chat",
            updated_at: Date.now(),
            agent_key: "main",
            workspace_dir: null,
            pinned: false,
            archived: true,
            project_id: null,
        };
        listSessions.mockResolvedValue([archivedSession]);
        const archiveThread = vi.fn(async () => {});
        const selectThread = vi.fn();
        render(
            <ThreadSidebar
                threads={[thread]}
                projects={[]}
                appVersion={null}
                dispatch={{ ...dispatch(), archiveThread, selectThread }}
            />,
        );

        fireEvent.click(screen.getByRole("button", { name: "Archived" }));
        expect(await screen.findByText("Old Chat")).toBeTruthy();
        expect(listSessions).toHaveBeenCalledWith({ archived: "only" });

        fireEvent.click(screen.getByTitle("Old Chat"));
        await waitFor(() => {
            expect(archiveThread).toHaveBeenCalledWith("ses_old", false);
            expect(selectThread).toHaveBeenCalledWith("ses_old");
        });
        expect(screen.queryByText("Old Chat")).toBeNull();
    });
});
