/** Bottom status bar: two rows, running state on top and environment/help below.
 *
 * Row 1 (dynamic): status dot, model, provider, permission mode — context usage
 * on the right.
 * Row 2 (static): shortened workspace path, git branch — shortcuts on the right.
 * Optional pieces drop in a fixed order as the terminal narrows; the status dot
 * and model name are always kept.
 */
import { useEffect } from "react";
import { homedir } from "node:os";
import { useTerminalDimensions } from "@opentui/react";
import { useTheme } from "../context/theme.tsx";
import {
    modelLabel,
    providerLabel,
} from "../lib/catalog.ts";
import { useApp } from "../context/app.tsx";
import { displayWidth } from "../lib/display-width.ts";
import { getGoal } from "../lib/goal.ts";
import { formatDuration, getLoop } from "../lib/loop.ts";
import { ensureSessionContext } from "../lib/session-context.ts";
import { deriveAgentStatus, lastAssistantStatus } from "../lib/status.ts";
import {
    SHORTCUTS_COMPACT,
    SHORTCUTS_FULL,
    shortenPath,
    shortcutText,
    statusDensity,
} from "../lib/status-format.ts";
import { useApprovalStore } from "../stores/approval-store.ts";
import { useAskUserStore } from "../stores/ask-user-store.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";
import { MODE_LABEL, usePermissionStore } from "../stores/permission-store.ts";
import { useSubagentTasks, isSubagentActive } from "../lib/subagents.ts";
import { useCtx } from "../stores/ctx-store.ts";
import { useGoal, useGoalStore } from "../stores/goal-store.ts";
import { useLoop, useLoopStore } from "../stores/loop-store.ts";
import { WORKSPACE_DIR } from "../workspace.ts";
import { ContextMeter } from "./status/ContextMeter.tsx";
import { ShortcutHints } from "./status/ShortcutHints.tsx";
import { StatusGlyph } from "./status/StatusGlyph.tsx";
import { StatusLine } from "./status/StatusLine.tsx";

const PADDING_X = 2;

export function StatusBar() {
    const theme = useTheme();
    const dimensions = useTerminalDimensions();
    const contentWidth = Math.max(1, dimensions.width - PADDING_X * 2);

    const isStreaming = useChatStore((state) => state.isStreaming);
    const provider = useChatStore((state) => state.provider);
    const model = useChatStore((state) => state.model);
    const reasoningEffort = useChatStore((state) => state.reasoningEffort);
    const agentName = useChatStore((state) => state.agentName);
    const sessionId = useChatStore((state) => state.sessionId);
    const assistantStatus = useChatStore((state) =>
        lastAssistantStatus(state.messages),
    );
    const hasApproval = useApprovalStore((state) => state.pending !== null);
    const hasQuestion = useAskUserStore((state) => state.active !== null);
    const { used, limit, percent } = useCtx(sessionId);
    const goal = useGoal(sessionId);
    const loop = useLoop(sessionId);
    const mode = usePermissionStore((state) => state.mode);
    const modeColor =
        mode === "dontAsk"
            ? theme.feedback.error
            : mode === "acceptEdits"
              ? theme.feedback.running
              : theme.text.muted;

    const catalog = useApp().catalog;
    const app = useApp();
    const branch = app.branch;

    // Live turns are driven by SSE data-nova-context; a session seen for the
    // first time gets one read, and every later switch reads its own bucket.
    useEffect(() => {
        if (sessionId) {
            ensureSessionContext(sessionId);
        }
    }, [sessionId]);

    // One goal read per session switch, no polling; `/goal` refreshes the
    // store itself. A refusal clears the badge instead of leaving a stale one.
    useEffect(() => {
        if (!sessionId) return;
        const current = sessionId;
        getGoal(current).then(
            ({ goal }) => useGoalStore.getState().setGoal(current, goal),
            () => useGoalStore.getState().setGoal(current, null),
        );
    }, [sessionId]);

    // One loop read per session switch, same contract as the goal read.
    useEffect(() => {
        if (!sessionId) return;
        const current = sessionId;
        getLoop(current).then(
            ({ loop }) => useLoopStore.getState().setLoop(current, loop),
            () => useLoopStore.getState().setLoop(current, null),
        );
    }, [sessionId]);

    const status = deriveAgentStatus({
        isStreaming,
        hasApproval,
        hasQuestion,
        lastAssistantStatus: assistantStatus,
    });
    const density = statusDensity(dimensions.width);
    const subagentTasks = useSubagentTasks(sessionId, !!sessionId);
    const runningCount = subagentTasks.filter(isSubagentActive).length;
    const shortcuts = density.compactHints
        ? SHORTCUTS_COMPACT
        : SHORTCUTS_FULL;
    const branchText = !density.hideBranch && branch ? `⎇ ${branch}` : "";
    const reserved =
        displayWidth(shortcutText(shortcuts)) +
        2 +
        (branchText ? displayWidth(branchText) + 1 : 0);
    const pathWidth = Math.max(8, contentWidth - reserved);
    const path = shortenPath(WORKSPACE_DIR, homedir(), pathWidth);
    const modelName = modelLabel(catalog, provider, model);
    const providerName = providerLabel(catalog, provider);
    const loopBadge =
        loop?.status === "active"
            ? `loop ${
                  loop.mode === "fixed"
                      ? loop.interval_seconds !== null
                          ? formatDuration(loop.interval_seconds)
                          : "fixed"
                      : "self"
              } ${
                  loop.max_ticks > 0
                      ? `${loop.ticks}/${loop.max_ticks}`
                      : loop.times_limit !== null
                        ? `${loop.ticks}/${loop.times_limit}`
                        : `${loop.ticks}/∞`
              }`
            : loop?.status === "paused"
              ? "loop paused"
              : null;

    return (
        <box
            flexDirection="column"
            paddingX={PADDING_X}
            paddingY={0}
            marginTop={0}
            flexShrink={0}
            gap={0}
        >
            <StatusLine
                left={
                    <>
                        <StatusGlyph status={status} />
                        <text
                            fg={theme.primary.muted}
                            content={agentName || "main"}
                            wrapMode="none"
                            flexShrink={0}
                        />
                        <text fg={theme.text.muted} content="·" flexShrink={0} />
                        <text
                            fg={theme.text.base}
                            content={modelName || model || "no model"}
                            wrapMode="none"
                            truncate
                            flexShrink={1}
                            minWidth={0}
                        />
                        {density.hideProvider || !providerName ? null : (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                <text
                                    fg={theme.text.muted}
                                    content={providerName}
                                    wrapMode="none"
                                    flexShrink={0}
                                />
                            </>
                        )}
                        {reasoningEffort ? (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                <text
                                    fg={theme.feedback.running}
                                    content={reasoningEffort}
                                    wrapMode="none"
                                    flexShrink={0}
                                />
                            </>
                        ) : null}
                        {density.hideMode ? null : (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                {/* Red once prompts are off: a mode the user
                                    forgot is how a refusal gets mistaken for a
                                    broken tool. */}
                                <text
                                    fg={modeColor}
                                    content={MODE_LABEL[mode]}
                                    wrapMode="none"
                                    flexShrink={0}
                                />
                            </>
                        )}
                        {runningCount > 0 && !density.compactHints ? (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                <box
                                    flexDirection="row"
                                    flexShrink={0}
                                    onMouseUp={() =>
                                        useSubagentPanelStore.getState().toggle()
                                    }
                                >
                                    <text
                                        fg={theme.primary.base}
                                        content="↓"
                                        wrapMode="none"
                                        flexShrink={0}
                                    />
                                    <text
                                        fg={theme.text.muted}
                                        content={` ${runningCount} subagent${runningCount === 1 ? "" : "s"}`}
                                        wrapMode="none"
                                        flexShrink={0}
                                    />
                                </box>
                            </>
                        ) : null}
                        {goal && goal.status !== "complete" ? (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                <text
                                    fg={
                                        goal.status === "active"
                                            ? theme.feedback.running
                                            : theme.text.muted
                                    }
                                    content={
                                        goal.status === "active"
                                            ? `goal ${goal.rounds}/${goal.max_rounds}`
                                            : goal.status === "paused"
                                              ? "goal paused"
                                              : goal.status === "blocked"
                                                ? "goal blocked"
                                                : goal.status === "usage_limited"
                                                  ? "goal usage limited"
                                                  : "goal budget"
                                    }
                                    wrapMode="none"
                                    flexShrink={0}
                                />
                            </>
                        ) : null}
                        {loopBadge ? (
                            <>
                                <text
                                    fg={theme.text.muted}
                                    content="·"
                                    flexShrink={0}
                                />
                                <text
                                    fg={
                                        loop?.status === "active"
                                            ? theme.feedback.running
                                            : theme.text.muted
                                    }
                                    content={loopBadge}
                                    wrapMode="none"
                                    flexShrink={0}
                                />
                            </>
                        ) : null}
                    </>
                }
                right={
                    <ContextMeter
                        used={used}
                        limit={limit}
                        percent={percent}
                        density={density}
                    />
                }
            />
            <StatusLine
                left={
                    <>
                        <text
                            fg={theme.text.faint}
                            content={path}
                            wrapMode="none"
                            truncate
                            flexShrink={1}
                            minWidth={0}
                        />
                        {branchText ? (
                            <text
                                fg={theme.text.muted}
                                content={branchText}
                                wrapMode="none"
                                flexShrink={0}
                            />
                        ) : null}
                    </>
                }
                right={<ShortcutHints shortcuts={shortcuts} />}
            />
        </box>
    );
}
