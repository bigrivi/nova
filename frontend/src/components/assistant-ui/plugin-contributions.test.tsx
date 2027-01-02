// @vitest-environment jsdom

import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchPluginContributions } from "../../lib/nova-api";
import { useBackgroundTaskStore } from "../../stores/background-task-store";
import { useConversationStore } from "../../stores/conversation-store";
import type {
    NovaBackgroundTask,
    NovaPluginContribution,
} from "../../types/nova";
import { PluginContributionsPanel } from "./plugin-contributions";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("../../lib/nova-api", () => ({
    fetchPluginContributions: vi.fn(),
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

afterEach(() => {
    vi.mocked(fetchPluginContributions).mockReset();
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
});
