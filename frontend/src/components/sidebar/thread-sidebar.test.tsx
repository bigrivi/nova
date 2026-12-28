// @vitest-environment jsdom
//
// The thread row's "more actions" menu carries Export next to rename/pin/
// delete; selecting it downloads the whole chat through nova-api.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "../../i18n";
import type { NovaThreadSummary } from "../../types/nova";
import { ThreadSidebar, type SidebarDispatch } from "./thread-sidebar";

const downloadSessionExport = vi.hoisted(() => vi.fn(async () => "my-chat.md"));

vi.mock("@/lib/nova-api", () => ({ downloadSessionExport }));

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
        moveThread: noop,
        deleteThread: noop,
        createProject: async () => null,
        newThreadInProject: noop,
        renameProject: noop,
        deleteProject: noop,
        openSettings: noop,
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
