/** Bottom status bar: two rows, running state on top and environment/help below.
 *
 * Which items appear, and in what order, comes from the `statusline` section
 * of $NOVA_HOME/tui.json (see lib/statusline-config.ts); the status dot is
 * always kept. Optional pieces still drop in a fixed order as the terminal
 * narrows; the status dot and model name are never dropped by density.
 */
import { useEffect, type ReactNode } from "react";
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
    resolveStatuslineLayout,
    sessionStatuslineLabel,
    versionStatuslineLabel,
    type StatuslineItemId,
} from "../lib/statusline-config.ts";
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
import { useStatuslineStore } from "../stores/statusline-store.ts";
import { useSubagentPanelStore } from "../stores/subagent-panel-store.ts";
import { MODE_LABEL, usePermissionStore } from "../stores/permission-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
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

    const statuslineEnabled = useStatuslineStore((state) => state.enabled);
    const statuslineItems = useStatuslineStore((state) => state.items);

    // Read tui.json once; /statusline keeps the store in sync afterwards.
    useEffect(() => {
        useStatuslineStore.getState().hydrate();
    }, []);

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
    const activeTabTitle = useTabStore((state) => {
        const tab = state.tabs.find((item) => item.id === state.activeId);
        return tab?.title ?? "";
    });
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
    const showShortcutsInWidthCalc = statuslineItems.includes("shortcuts");
    const reserved =
        (showShortcutsInWidthCalc ? displayWidth(shortcutText(shortcuts)) + 2 : 0) +
        (branchText && statuslineItems.includes("branch")
            ? displayWidth(branchText) + 1
            : 0);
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
    const goalText =
        goal && goal.status !== "complete"
            ? goal.status === "active"
                ? `goal ${goal.rounds}/${goal.max_rounds}`
                : goal.status === "paused"
                  ? "goal paused"
                  : goal.status === "blocked"
                    ? "goal blocked"
                    : goal.status === "usage_limited"
                      ? "goal usage limited"
                      : "goal budget"
            : null;
    const sessionText = sessionStatuslineLabel(activeTabTitle, sessionId);
    const versionText = versionStatuslineLabel(process.env.NOVA_VERSION);

    if (!statuslineEnabled) return null;

    const layout = resolveStatuslineLayout(statuslineItems);

    const plain = (
        id: StatuslineItemId,
        fg: string,
        content: string,
        truncateItem = false,
    ): ReactNode => (
        <text
            key={id}
            fg={fg}
            content={content}
            wrapMode="none"
            truncate={truncateItem}
            flexShrink={truncateItem ? 1 : 0}
            minWidth={truncateItem ? 0 : undefined}
        />
    );

    const topLeftNode = (id: StatuslineItemId): ReactNode | null => {
        switch (id) {
            case "agent":
                return plain(id, theme.primary.muted, agentName || "main");
            case "model":
                return plain(
                    id,
                    theme.text.base,
                    modelName || model || "no model",
                    true,
                );
            case "provider":
                return !density.hideProvider && providerName
                    ? plain(id, theme.text.muted, providerName)
                    : null;
            case "reasoning":
                return reasoningEffort
                    ? plain(id, theme.feedback.running, reasoningEffort)
                    : null;
            case "mode":
                // Red once prompts are off: a mode the user forgot is how a
                // refusal gets mistaken for a broken tool.
                return density.hideMode
                    ? null
                    : plain(id, modeColor, MODE_LABEL[mode]);
            case "subagents":
                return runningCount > 0 && !density.compactHints ? (
                    <box
                        key={id}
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
                ) : null;
            case "goal":
                return goalText
                    ? plain(
                          id,
                          goal?.status === "active"
                              ? theme.feedback.running
                              : theme.text.muted,
                          goalText,
                      )
                    : null;
            case "loop":
                return loopBadge
                    ? plain(
                          id,
                          loop?.status === "active"
                              ? theme.feedback.running
                              : theme.text.muted,
                          loopBadge,
                      )
                    : null;
            case "session":
                return sessionText
                    ? plain(id, theme.text.muted, sessionText, true)
                    : null;
            case "version":
                return versionText
                    ? plain(id, theme.text.faint, versionText)
                    : null;
            default:
                return null;
        }
    };

    const bottomLeftNode = (id: StatuslineItemId): ReactNode | null => {
        if (id === "cwd") {
            return path ? plain(id, theme.text.faint, path, true) : null;
        }
        return branchText ? plain(id, theme.text.muted, branchText) : null;
    };

    const withSeparators = (nodes: ReactNode[]): ReactNode[] =>
        nodes.flatMap((node, index) =>
            index === 0
                ? [node]
                : [
                      <text
                          key={`sep-${index}`}
                          fg={theme.text.muted}
                          content="·"
                          flexShrink={0}
                      />,
                      node,
                  ],
        );

    const topLeftNodes = layout.topLeft
        .map((id) => topLeftNode(id))
        .filter((node): node is ReactNode => node !== null);
    const bottomLeftNodes = layout.bottomLeft
        .map((id) => bottomLeftNode(id))
        .filter((node): node is ReactNode => node !== null);
    const showContext = layout.topRight.includes("context");
    const showShortcuts = layout.bottomRight.includes("shortcuts");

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
                        {withSeparators(topLeftNodes)}
                    </>
                }
                right={
                    showContext ? (
                        <ContextMeter
                            used={used}
                            limit={limit}
                            percent={percent}
                            density={density}
                        />
                    ) : null
                }
            />
            {bottomLeftNodes.length > 0 || showShortcuts ? (
                <StatusLine
                    left={<>{withSeparators(bottomLeftNodes)}</>}
                    right={
                        showShortcuts ? (
                            <ShortcutHints shortcuts={shortcuts} />
                        ) : null
                    }
                />
            ) : null}
        </box>
    );
}
