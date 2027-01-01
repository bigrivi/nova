// @vitest-environment jsdom

import { act, cleanup, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
    clearGoal,
    compactSession,
    fetchPrComments,
    fetchSessionContext,
    fetchSlashCommands,
    getGoal,
    getSessionLoop,
    listMessages,
    pauseGoal,
    resumeGoal,
    setGoal,
    setLoop,
    steerChat,
    updateLoop,
} from "../../lib/nova-api";
import { useApprovalStore } from "../../stores/approval-store";
import { useBtwStore } from "../../stores/btw-store";
import { usePrCommentsStore } from "../../stores/pr-comments-store";
import { useChangesStore } from "../../stores/changes-store";
import { useComposerStore } from "../../stores/composer-store";
import { useContextUsageStore } from "../../stores/context-usage-store";
import { useConversationStore } from "../../stores/conversation-store";
import { useNoticeStore } from "../../stores/notice-store";
import { useQueueStore } from "../../stores/queue-store";
import type { NovaGoal, NovaLoop, NovaSlashCommands } from "../../types/nova";
import { useNovaRuntime } from "./useNovaRuntime";

vi.mock("@assistant-ui/react", () => ({
    AuiConfig: () => ({}),
    CompositeAttachmentAdapter: class {
        send = vi.fn();
    },
    SimpleImageAttachmentAdapter: class {},
    SimpleTextAttachmentAdapter: class {},
    Tools: () => ({}),
    useExternalStoreRuntime: () => ({
        thread: {
            composer: {
                getState: () => ({ attachments: [] }),
                clearAttachments: () => {},
            },
        },
    }),
}));

vi.mock("../../components/assistant-ui/toolkit", () => ({ toolkit: {} }));

vi.mock("../../lib/nova-api", () => ({
    fetchPrComments: vi.fn(),
    fetchSlashCommands: vi.fn(),
    fetchSessionContext: vi.fn(),
    getGoal: vi.fn(),
    setGoal: vi.fn(),
    pauseGoal: vi.fn(),
    resumeGoal: vi.fn(),
    clearGoal: vi.fn(),
    getSessionLoop: vi.fn(),
    setLoop: vi.fn(),
    updateLoop: vi.fn(),
    compactSession: vi.fn(),
    listMessages: vi.fn(),
    steerChat: vi.fn(),
}));

const catalog: NovaSlashCommands = {
    commands: [
        {
            name: "review",
            description: "Review code",
            body: "Review $1",
            scope: "project",
        },
    ],
    skills: [
        {
            id: "review",
            name: "Reviewer",
            description: "Skill review",
            body: "Skill $1",
            scope: "user",
        },
    ],
};

function makeDeps() {
    return {
        setThreadMessages: vi.fn(),
        submitPrompt: vi.fn(async () => {}),
        regenerate: vi.fn(async () => {}),
        handleCancel: vi.fn(async () => {}),
        switchToDraftThread: vi.fn(),
        selectThread: vi.fn(),
        handleRenameThread: vi.fn(async () => {}),
        handleDeleteThread: vi.fn(async () => {}),
        slashWorkspaceDir: "/ws",
    };
}

const goal: NovaGoal = {
    id: "g1",
    objective: "ship it",
    status: "active",
    reason: "",
    rounds: 0,
    max_rounds: 10,
    stalls: 0,
    updated_at: 0,
    token_budget: null,
    tokens_used: 0,
    parse_failures: 0,
    transport_failures: 0,
};

const loop: NovaLoop = {
    id: "l1",
    session_id: "sess-1",
    prompt: "poll CI",
    mode: "fixed",
    interval_seconds: 300,
    ticks: 0,
    max_ticks: 0,
    times_limit: 3,
    until_condition: "",
    until_command: "",
    forever: false,
    status: "active",
    next_run_at: null,
    last_run_at: null,
    last_status: "",
    last_error: "",
    quiet_streak: 0,
    created_at: 0,
    updated_at: 0,
    expires_at: null,
};

beforeEach(() => {
    cleanup();
    vi.mocked(fetchSlashCommands).mockReset();
    vi.mocked(fetchSlashCommands).mockResolvedValue(catalog);
    vi.mocked(setGoal).mockReset().mockResolvedValue(goal);
    vi.mocked(getGoal).mockReset().mockResolvedValue(goal);
    vi.mocked(pauseGoal).mockReset().mockResolvedValue({ ...goal, status: "paused" });
    vi.mocked(resumeGoal).mockReset().mockResolvedValue(goal);
    vi.mocked(clearGoal).mockReset().mockResolvedValue(null);
    vi.mocked(getSessionLoop).mockReset().mockResolvedValue(loop);
    vi.mocked(setLoop).mockReset().mockResolvedValue(loop);
    vi.mocked(updateLoop).mockReset().mockResolvedValue({ ...loop, status: "paused" });
    vi.mocked(compactSession).mockReset().mockResolvedValue({ compacted: true });
    vi.mocked(steerChat)
        .mockReset()
        .mockResolvedValue({ status: "steering", position: 1, item_id: "srv-1" });
    useApprovalStore.setState({ pending: null, pendingBySession: {} });
    vi.mocked(listMessages).mockReset().mockResolvedValue([]);
    vi.mocked(fetchSessionContext).mockReset().mockResolvedValue({
        used: 10,
        limit: 100,
        percent: 10,
        message_count: 2,
        prompt_tokens: 0,
        cached_tokens: 0,
        hit_rate: null,
    });
    useComposerStore.getState().clear();
    useBtwStore.getState().close();
    usePrCommentsStore.getState().close();
    useChangesStore.getState().close();
    vi.mocked(fetchPrComments).mockReset();
    useNoticeStore.getState().clear();
    useQueueStore.getState().clearAll();
    useConversationStore.setState({
        currentThreadId: "sess-1",
        threads: [],
        messagesByThreadId: { "sess-1": [] },
        runningByThread: {},
    });
    useContextUsageStore.setState({ bySession: {} });
});

async function submitText(deps: ReturnType<typeof makeDeps>, text: string) {
    useComposerStore.getState().setText(text);
    const { result } = renderHook(() => useNovaRuntime(deps));
    await act(async () => {
        await result.current.handleComposerSubmit();
    });
}

describe("useNovaRuntime slash expansion on submit", () => {
    it("expands a known custom command and keeps the raw slash text as title source", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/review foo");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "Review foo",
            undefined,
            "/review foo",
        );
    });

    it("sends an unknown slash word unchanged", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/nope x");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "/nope x",
            undefined,
            undefined,
        );
    });

    it("expands a shadowed skill via the skill: prefix", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/skill:review foo");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "Skill foo",
            undefined,
            "/skill:review foo",
        );
    });
});

describe("useNovaRuntime built-in slash commands", () => {
    it("sets a goal via the API instead of submitting a prompt", async () => {
        const deps = makeDeps();
        await submitText(deps, "/goal ship it");

        expect(setGoal).toHaveBeenCalledWith("sess-1", "ship it");
        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useNoticeStore.getState().message).toContain("Goal active");
        expect(useComposerStore.getState().text).toBe("");
    });

    it("steers a normal message while streaming instead of dropping it", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });

        await submitText(deps, "queued please");

        expect(steerChat).toHaveBeenCalledWith("sess-1", {
            message: "queued please",
            displayText: undefined,
            attachments: undefined,
        });
        expect(deps.submitPrompt).not.toHaveBeenCalled();
        const queued = useQueueStore.getState().byThread["sess-1"];
        expect(queued).toHaveLength(1);
        expect(queued?.[0]).toMatchObject({
            text: "queued please",
            steer: true,
            steerId: "srv-1",
        });
        expect(useComposerStore.getState().text).toBe("");
    });

    it("falls back to a plain queued item with a notice when steer fails", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });
        vi.mocked(steerChat).mockResolvedValueOnce(null);

        await submitText(deps, "queued please");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        const queued = useQueueStore.getState().byThread["sess-1"];
        expect(queued).toHaveLength(1);
        expect(queued?.[0]?.text).toBe("queued please");
        expect(queued?.[0]?.steer).toBeUndefined();
        expect(queued?.[0]?.steerId).toBeUndefined();
        expect(useNoticeStore.getState().message).toContain(
            "composer.steerUnavailable",
        );
        expect(useComposerStore.getState().text).toBe("");
    });

    it("enqueues locally without steering while an approval is pending", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });
        useApprovalStore.setState({
            pendingBySession: {
                "sess-1": [
                    {
                        sessionId: "sess-1",
                        requestId: "r-1",
                        command: "ls",
                        description: "",
                        toolName: "shell",
                        rememberable: true,
                        family: "",
                        scriptScoped: false,
                        dangerous: false,
                        workspace: "",
                        target: "",
                    },
                ],
            },
        });

        await submitText(deps, "queued please");

        expect(steerChat).not.toHaveBeenCalled();
        expect(deps.submitPrompt).not.toHaveBeenCalled();
        const queued = useQueueStore.getState().byThread["sess-1"];
        expect(queued).toHaveLength(1);
        expect(queued?.[0]?.text).toBe("queued please");
        expect(queued?.[0]?.steer).toBeUndefined();
        expect(useComposerStore.getState().text).toBe("");
    });

    it("shows goal status for bare /goal and passes backend detail through on failure", async () => {
        const deps = makeDeps();
        await submitText(deps, "/goal");
        expect(getGoal).toHaveBeenCalledWith("sess-1");
        expect(useNoticeStore.getState().message).toContain("Goal active");

        vi.mocked(pauseGoal).mockRejectedValueOnce(
            new Error("No active goal to pause."),
        );
        await submitText(deps, "/goal pause");
        expect(useNoticeStore.getState().message).toContain(
            "No active goal to pause.",
        );
        expect(deps.submitPrompt).not.toHaveBeenCalled();
    });

    it("prefers the built-in over a custom command with the same name", async () => {
        const deps = makeDeps();
        vi.mocked(fetchSlashCommands).mockResolvedValue({
            commands: [
                {
                    name: "goal",
                    description: "Custom",
                    body: "Custom $1",
                    scope: "user",
                },
            ],
            skills: [],
        });
        await submitText(deps, "/goal mine");

        expect(setGoal).toHaveBeenCalledWith("sess-1", "mine");
        expect(deps.submitPrompt).not.toHaveBeenCalled();
    });

    it("sets a loop with TUI-parsed args and shows its status line", async () => {
        const deps = makeDeps();
        await submitText(deps, "/loop 5m poll CI --times 3");

        expect(setLoop).toHaveBeenCalledWith("sess-1", {
            action: "set",
            prompt: "poll CI",
            interval_seconds: 300,
            times_limit: 3,
        });
        expect(useNoticeStore.getState().message).toContain("Loop active");
        expect(deps.submitPrompt).not.toHaveBeenCalled();
    });

    it("surfaces the loop usage line for malformed set args", async () => {
        const deps = makeDeps();
        await submitText(deps, "/loop poll --times");
        expect(setLoop).not.toHaveBeenCalled();
        expect(useNoticeStore.getState().message).toContain("Usage: /loop");
    });

    it("refuses writes while streaming but allows reads", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });

        await submitText(deps, "/goal ship it");
        expect(setGoal).not.toHaveBeenCalled();
        expect(useNoticeStore.getState().message).toContain(
            "builtinBusyWait",
        );

        await submitText(deps, "/context");
        expect(fetchSessionContext).toHaveBeenCalledWith("sess-1");
        expect(useNoticeStore.getState().message).toContain("Context 10/100");
    });

    it("asks for a session first when there is none (draft)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({ currentThreadId: "__draft__" });
        await submitText(deps, "/goal ship it");

        expect(setGoal).not.toHaveBeenCalled();
        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useNoticeStore.getState().message).toContain(
            "builtinNeedSession",
        );
    });

    it("/new switches to the draft thread and /clear empties messages and context", async () => {
        const deps = makeDeps();
        await submitText(deps, "/new");
        expect(deps.switchToDraftThread).toHaveBeenCalled();

        useContextUsageStore
            .getState()
            .setForSession("sess-1", { used: 1, limit: 2, percent: 50 });
        await submitText(deps, "/clear");
        expect(deps.setThreadMessages).toHaveBeenCalledWith("sess-1", []);
        expect(
            useContextUsageStore.getState().bySession["sess-1"],
        ).toBeUndefined();
    });

    it("/btw without a session asks for one first (draft)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({ currentThreadId: "__draft__" });
        await submitText(deps, "/btw why three attempts?");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useBtwStore.getState().question).toBeNull();
        expect(useNoticeStore.getState().message).toContain(
            "builtinNeedSession",
        );
    });

    it("/btw with a session opens the side-question panel instead of submitting", async () => {
        const deps = makeDeps();
        await submitText(deps, "/btw why three attempts?");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useBtwStore.getState().sessionId).toBe("sess-1");
        expect(useBtwStore.getState().question).toBe("why three attempts?");
        expect(useComposerStore.getState().text).toBe("");
    });

    it("/btw is allowed while streaming (a read)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });
        await submitText(deps, "/btw why three attempts?");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useBtwStore.getState().question).toBe("why three attempts?");
        expect(useNoticeStore.getState().message ?? "").not.toContain(
            "builtinBusyWait",
        );
    });

    it("/pr-comments without a session asks for one first (draft)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({ currentThreadId: "__draft__" });
        await submitText(deps, "/pr-comments");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(usePrCommentsStore.getState().sessionId).toBeNull();
        expect(useNoticeStore.getState().message).toContain(
            "builtinNeedSession",
        );
    });

    it("/pr-comments with a session opens the panel, ignoring extra args", async () => {
        const deps = makeDeps();
        await submitText(deps, "/pr-comments 42");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(usePrCommentsStore.getState().sessionId).toBe("sess-1");
        expect(useComposerStore.getState().text).toBe("");
        // The dialog fetches on open; dispatch itself must not.
        expect(fetchPrComments).not.toHaveBeenCalled();
    });

    it("/pr-comments is allowed while streaming (a read)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });
        await submitText(deps, "/pr-comments");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(usePrCommentsStore.getState().sessionId).toBe("sess-1");
        expect(useNoticeStore.getState().message ?? "").not.toContain(
            "builtinBusyWait",
        );
    });

    it("/diff without a session asks for one first (draft)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({ currentThreadId: "__draft__" });
        await submitText(deps, "/diff");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useChangesStore.getState().sessionId).toBeNull();
        expect(useNoticeStore.getState().message).toContain(
            "builtinNeedSession",
        );
    });

    it("/diff with a session opens the panel, ignoring extra args", async () => {
        const deps = makeDeps();
        await submitText(deps, "/diff src/app.ts");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useChangesStore.getState().sessionId).toBe("sess-1");
        expect(useComposerStore.getState().text).toBe("");
    });

    it("/diff is allowed while streaming (a read)", async () => {
        const deps = makeDeps();
        useConversationStore.setState({
            runningByThread: { "sess-1": true },
        });
        await submitText(deps, "/diff");

        expect(deps.submitPrompt).not.toHaveBeenCalled();
        expect(useChangesStore.getState().sessionId).toBe("sess-1");
        expect(useNoticeStore.getState().message ?? "").not.toContain(
            "builtinBusyWait",
        );
    });

    it("/compact reloads messages and context after compacting", async () => {
        const deps = makeDeps();
        await submitText(deps, "/compact");

        expect(compactSession).toHaveBeenCalledWith("sess-1");
        expect(listMessages).toHaveBeenCalledWith("sess-1");
        expect(deps.setThreadMessages).toHaveBeenCalledWith("sess-1", []);
        expect(
            useContextUsageStore.getState().bySession["sess-1"]?.used,
        ).toBe(10);
    });
});
