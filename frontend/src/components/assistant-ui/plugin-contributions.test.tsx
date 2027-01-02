// @vitest-environment jsdom

import {
    act,
    cleanup,
    fireEvent,
    render,
    screen,
    waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchPluginContributions } from "../../lib/nova-api";
import { useBackgroundTaskStore } from "../../stores/background-task-store";
import { useConversationStore } from "../../stores/conversation-store";
import { usePluginFrameStore } from "../../stores/plugin-frame-store";
import type {
    NovaBackgroundTask,
    NovaPluginContribution,
} from "../../types/nova";
import { PluginContributionsPanel } from "./plugin-contributions";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

const loaderMock = vi.hoisted(() => ({
    panels: [] as unknown[],
    disposeCalls: [] as Array<[string, string]>,
    listeners: new Set<() => void>(),
}));

vi.mock("../../lib/plugin-code-loader", () => ({
    loadGuiCodeEntrypoints: vi.fn(async () => {}),
    getCodePanels: () => loaderMock.panels,
    subscribeCodePanels: (listener: () => void) => {
        loaderMock.listeners.add(listener);
        return () => {
            loaderMock.listeners.delete(listener);
        };
    },
    disposeCodePanel: (plugin: string, id: string) => {
        loaderMock.disposeCalls.push([plugin, id]);
        return true;
    },
    disposeAllGuiCodeEntrypoints: vi.fn(),
}));

vi.mock("../../lib/nova-api", () => ({
    fetchPluginContributions: vi.fn(),
    // Delegate to the stubbed global fetch so panel requests stay observable.
    apiFetch: vi.fn((path: string, init?: RequestInit) =>
        globalThis.fetch(path, init),
    ),
    listMessagesPage: vi.fn(async () => ({ items: [], cursor: null })),
}));

function descriptor(
    overrides: Partial<NovaPluginContribution> = {},
): NovaPluginContribution {
    return {
        plugin: "test-plugin",
        id: "board-1",
        client: "both",
        slot: "gui-right-panel",
        order: 0,
        kind: "task-board",
        ...overrides,
    };
}

function task(
    overrides: Partial<NovaBackgroundTask> & { task_id: string },
): NovaBackgroundTask {
    return {
        kind: "subagent",
        session_id: "s1",
        label: "lane",
        status: "running",
        background: true,
        created_at_ms: 0,
        started_at_ms: 0,
        finished_at_ms: null,
        timeout_seconds: 0,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
        ...overrides,
    };
}

function seed(tasks: NovaBackgroundTask[]) {
    useConversationStore.setState({ currentThreadId: "s1" });
    useBackgroundTaskStore.setState({
        tasksById: Object.fromEntries(tasks.map((item) => [item.task_id, item])),
        tasksBySession: { s1: tasks },
    });
}

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function stubFetch(
    impl: (url: string, init?: RequestInit) => Promise<Response>,
) {
    const fetchMock = vi.fn(impl);
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
}

afterEach(() => {
    cleanup();
    loaderMock.panels = [];
    loaderMock.disposeCalls.length = 0;
    loaderMock.listeners.clear();
    vi.mocked(fetchPluginContributions).mockReset();
    vi.unstubAllGlobals();
    usePluginFrameStore.getState().clear();
    useBackgroundTaskStore.setState({ tasksById: {}, tasksBySession: {} });
});

describe("PluginContributionsPanel", () => {
    it("renders nothing without descriptors", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([]);
        seed([task({ task_id: "t1" })]);
        const { container } = render(<PluginContributionsPanel />);

        await waitFor(() =>
            expect(fetchPluginContributions).toHaveBeenCalledTimes(1),
        );
        expect(container.firstChild).toBeNull();
    });

    it("renders task-board rows from the seeded store", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        seed([
            task({
                task_id: "t1",
                status: "running",
                label: "Running lane",
                created_at_ms: 2,
                metadata: { target: "explorer" },
            }),
            task({
                task_id: "t2",
                status: "succeeded",
                label: "Done lane",
                created_at_ms: 1,
                metadata: { target: "fixer" },
            }),
            task({
                task_id: "other-session",
                session_id: "s2",
                label: "Wrong session",
            }),
            task({
                task_id: "not-subagent",
                kind: "bash",
                label: "Wrong kind",
            }),
        ]);
        const { container } = render(<PluginContributionsPanel />);

        expect(await screen.findByText("Running lane")).toBeTruthy();
        expect(screen.getByText("explorer")).toBeTruthy();
        expect(screen.getByText("Done lane")).toBeTruthy();
        expect(screen.getByText("fixer")).toBeTruthy();
        expect(screen.getByText("tasks.status.running")).toBeTruthy();
        expect(screen.getByText("tasks.status.succeeded")).toBeTruthy();
        expect(container.querySelector(".animate-spin")).not.toBeNull();
        expect(container.textContent).not.toContain("Wrong session");
        expect(container.textContent).not.toContain("Wrong kind");
    });

    it("shows the target-derived title instead of a raw lane label", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        seed([
            task({
                task_id: "t1",
                label: "lane:explorer",
                metadata: { target: "explorer" },
            }),
        ]);
        const { container } = render(<PluginContributionsPanel />);

        expect(await screen.findByText("explorer")).toBeTruthy();
        expect(container.textContent).not.toContain("lane:explorer");
    });

    it("prefers task_title over a raw lane label", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        seed([
            task({
                task_id: "t1",
                label: "lane:explorer",
                metadata: {
                    target: "explorer",
                    task_title: "Locate custom_field format line",
                },
            }),
        ]);
        const { container } = render(<PluginContributionsPanel />);

        expect(
            await screen.findByText("Locate custom_field format line"),
        ).toBeTruthy();
        expect(screen.getByText("explorer")).toBeTruthy();
        expect(container.textContent).not.toContain("lane:explorer");
    });

    it("skips unknown kinds", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({ kind: "unknown-card" }),
        ]);
        seed([task({ task_id: "t1" })]);
        const { container } = render(<PluginContributionsPanel />);

        await waitFor(() =>
            expect(fetchPluginContributions).toHaveBeenCalledTimes(1),
        );
        expect(container.firstChild).toBeNull();
    });

    it("ignores descriptors for other slots and clients", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({ id: "other-slot", slot: "gui-left-panel" }),
            descriptor({ id: "tui-only", client: "tui" }),
        ]);
        seed([task({ task_id: "t1" })]);
        const { container } = render(<PluginContributionsPanel />);

        await waitFor(() =>
            expect(fetchPluginContributions).toHaveBeenCalledTimes(1),
        );
        expect(container.firstChild).toBeNull();
    });

    it("renders nothing when there are no matching tasks", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        seed([]);
        const { container } = render(<PluginContributionsPanel />);

        await waitFor(() =>
            expect(fetchPluginContributions).toHaveBeenCalledTimes(1),
        );
        expect(container.firstChild).toBeNull();
    });

    it("renders task-board from the logical side-panel slot", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({ slot: "side-panel" }),
        ]);
        seed([task({ task_id: "t1", label: "Side lane" })]);
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("Side lane")).toBeTruthy();
    });

    it("renders list rows and runs an item action once, then refetches", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "list-1",
                slot: "side-panel",
                kind: "list",
                data: { route: "/items" },
                actions: [
                    {
                        id: "done",
                        label: "Done",
                        route: "/items/{item_id}/done",
                        method: "POST",
                        scope: "item",
                    },
                ],
            }),
        ]);
        seed([]);
        let getCount = 0;
        const fetchMock = stubFetch(async (_url, init) => {
            if (init?.method === "POST") return jsonResponse({});
            getCount += 1;
            return jsonResponse({
                items: [
                    {
                        id: "42",
                        title: getCount === 1 ? "First" : "First done",
                        subtitle: "sub",
                        status: "open",
                    },
                ],
            });
        });
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("First")).toBeTruthy();
        expect(screen.getByText("sub")).toBeTruthy();
        expect(screen.getByText("open")).toBeTruthy();
        expect(fetchMock).toHaveBeenCalledWith(
            "/api/plugins/test-plugin/items?session_id=s1",
            undefined,
        );

        fireEvent.click(screen.getByRole("button", { name: "Done" }));

        expect(await screen.findByText("First done")).toBeTruthy();
        const posts = fetchMock.mock.calls.filter(
            ([, init]) => init?.method === "POST",
        );
        expect(posts).toHaveLength(1);
        expect(posts[0][0]).toBe(
            "/api/plugins/test-plugin/items/42/done?session_id=s1",
        );
        expect(getCount).toBe(2);
    });

    it("renders key-value rows", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "kv-1",
                kind: "key-value",
                data: { route: "/meta" },
            }),
        ]);
        seed([]);
        stubFetch(async () =>
            jsonResponse({
                entries: [
                    { key: "owner", value: "ada" },
                    { key: "count", value: 3 },
                ],
            }),
        );
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("owner")).toBeTruthy();
        expect(screen.getByText("ada")).toBeTruthy();
        expect(screen.getByText("count")).toBeTruthy();
        expect(screen.getByText("3")).toBeTruthy();
    });

    it("renders markdown text without creating a script element", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "md-1",
                kind: "markdown",
                data: { route: "/notes" },
            }),
        ]);
        seed([]);
        stubFetch(async () =>
            jsonResponse({
                text: "# Hello\n\n<script>alert(1)</script>\n\nplain text",
            }),
        );
        const { container } = render(<PluginContributionsPanel />);

        expect(await screen.findByText("Hello")).toBeTruthy();
        expect(screen.getByText(/plain text/)).toBeTruthy();
        expect(container.querySelector("script")).toBeNull();
    });

    it("shows an error only in the failing panel", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "bad-1",
                kind: "list",
                data: { route: "/bad" },
            }),
            descriptor({
                id: "good-1",
                kind: "list",
                data: { route: "/good" },
            }),
        ]);
        seed([]);
        stubFetch(async (url) =>
            url.includes("/bad")
                ? jsonResponse({ detail: "boom" }, 500)
                : jsonResponse({ items: [{ id: "1", title: "Kept" }] }),
        );
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("Kept")).toBeTruthy();
        expect(
            await screen.findByText(/plugins\.failedToLoad/),
        ).toBeTruthy();
        expect(
            screen.getByRole("button", { name: "plugins.retry" }),
        ).toBeTruthy();
    });

    it("refetches on a refresh_on plugin frame for any session", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "list-refresh",
                kind: "list",
                data: { route: "/items", refresh_on: "items-changed" },
            }),
        ]);
        seed([]);
        let getCount = 0;
        const fetchMock = stubFetch(async () => {
            getCount += 1;
            return jsonResponse({
                items: [
                    {
                        id: "1",
                        title: getCount === 1 ? "Before" : "After",
                    },
                ],
            });
        });
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("Before")).toBeTruthy();
        act(() => {
            usePluginFrameStore.getState().applyPluginFrame({
                type: "plugin",
                pluginId: "test-plugin",
                kind: "items-changed",
                sessionId: "other-session",
                data: {},
            });
        });
        expect(await screen.findByText("After")).toBeTruthy();
        expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it("refetches descriptors on a contributions-changed frame", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        seed([task({ task_id: "t1", label: "Board lane" })]);
        const { container } = render(<PluginContributionsPanel />);

        expect(await screen.findByText("Board lane")).toBeTruthy();

        vi.mocked(fetchPluginContributions).mockResolvedValue([]);
        act(() => {
            usePluginFrameStore.getState().applyPluginFrame({
                type: "plugin",
                pluginId: "nova",
                kind: "contributions-changed",
                sessionId: "other-session",
                data: {},
            });
        });
        await waitFor(() => expect(container.firstChild).toBeNull());

        vi.mocked(fetchPluginContributions).mockResolvedValue([descriptor()]);
        act(() => {
            usePluginFrameStore.getState().applyPluginFrame({
                type: "plugin",
                pluginId: "nova",
                kind: "contributions-changed",
                sessionId: null,
                data: {},
            });
        });
        expect(await screen.findByText("Board lane")).toBeTruthy();
    });

    it("renders a code-registered panel in the right column", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "code-entry",
                kind: "code",
                entrypoints: {
                    gui: "/api/plugins/test-plugin/_entrypoint/gui",
                },
            }),
        ]);
        loaderMock.panels = [
            {
                plugin: "test-plugin",
                id: "code-1",
                client: "both",
                slot: "gui-right-panel",
                order: 1,
                kind: "code",
                render: () => <div>Code panel body</div>,
            },
        ];
        seed([]);
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("Code panel body")).toBeTruthy();
    });

    it("prefers the descriptor over a code panel with the same plugin and id", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "dup-1",
                kind: "list",
                data: { route: "/items" },
            }),
        ]);
        loaderMock.panels = [
            {
                plugin: "test-plugin",
                id: "dup-1",
                client: "both",
                slot: "gui-right-panel",
                order: 0,
                kind: "code",
                render: () => <div>Code dup body</div>,
            },
        ];
        seed([]);
        stubFetch(async () =>
            jsonResponse({ items: [{ id: "1", title: "Descriptor body" }] }),
        );
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("Descriptor body")).toBeTruthy();
        expect(screen.queryByText("Code dup body")).toBeNull();
        expect(loaderMock.disposeCalls).toEqual([["test-plugin", "dup-1"]]);
    });

    it("shows loading, then the empty state", async () => {
        vi.mocked(fetchPluginContributions).mockResolvedValue([
            descriptor({
                id: "list-empty",
                kind: "list",
                data: { route: "/items" },
            }),
        ]);
        seed([]);
        let resolveFetch: ((response: Response) => void) | undefined;
        stubFetch(
            () =>
                new Promise<Response>((resolve) => {
                    resolveFetch = resolve;
                }),
        );
        render(<PluginContributionsPanel />);

        expect(await screen.findByText("plugins.loading")).toBeTruthy();
        act(() => {
            resolveFetch?.(jsonResponse({ items: [] }));
        });
        expect(await screen.findByText("plugins.noItems")).toBeTruthy();
    });
});
