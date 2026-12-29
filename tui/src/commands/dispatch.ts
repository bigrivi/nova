/** Slash command dispatch: id -> action. Adding a command means adding one
 *  entry here; App.tsx does not need to change. */
import { resolveCommandId } from "../commands.ts";
import { btwOpenSession } from "../lib/btw.ts";
import type { ComposerCommandHandler } from "../components/Composer.tsx";
import { loadModels } from "../lib/catalog.ts";
import { compactOpenSession } from "../lib/compact-session.ts";
import { contextOpenSession } from "../lib/context-session.ts";
import { goalOpenSession } from "../lib/goal.ts";
import { loopOpenSession } from "../lib/loop.ts";
import { worktreeOpenSession } from "../lib/worktree.ts";
import { errorText } from "../lib/errors.ts";
import { exportOpenSession } from "../lib/export-session.ts";
import { forkOpenSession } from "../lib/fork-session.ts";
import { initMemoryOpenSession } from "../lib/init-memory.ts";
import {
    expandCustomCommand,
    findCustomCommand,
} from "../lib/custom-commands.ts";
import { findMenuSkill } from "../lib/skill-commands.ts";
import { prCommentsOpenSession } from "../lib/pr-comments.ts";
import { renameOpenSession } from "../lib/rename-session.ts";
import { statuslineOpenSession } from "../lib/statusline.ts";
import { closeTab, openDraftTab, reopenLastClosed } from "../lib/tab-actions.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useCtxStore } from "../stores/ctx-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";
import { useSidebarStore } from "../stores/sidebar-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    regenerateLastAnswer,
    runChatStream,
} from "../stream/chat-stream.ts";

/** Arguments that followed the command id on the composer line */
export type Args = Parameters<ComposerCommandHandler>[1];

export interface CommandContext {
    onExit: () => void;
}

export type CommandHandler = (ctx: CommandContext, args: Args) => void;

/** A handler that opens the given screen */
function openScreen(screen: Screen): CommandHandler {
    return () => {
        useScreenStore.getState().open(screen);
    };
}

/** A handler that runs an async task and reports its outcome as a toast */
function runWithToast(
    failLabel: string,
    task: () => Promise<string>,
): CommandHandler {
    return () => {
        void task()
            .then((message) => {
                useToastStore.getState().show(message, 3000);
            })
            .catch((err: unknown) => {
                useToastStore
                    .getState()
                    .show(
                        `${failLabel} failed: ${errorText(err)}`,
                        4000,
                    );
            });
    };
}

/** Variants needs the model list first: a model without reasoning efforts
 *  has nothing to show, so the screen opens only once that is ruled out. */
function openVariants(): void {
    const current = useChatStore.getState();
    void loadModels()
        .then((models) => {
            const match = models.find(
                (m) =>
                    m.provider === current.provider &&
                    m.model === current.model,
            );
            if (!match || match.efforts.length === 0) {
                useToastStore
                    .getState()
                    .show(
                        "this model has no reasoning effort levels configured",
                        3000,
                    );
                return;
            }
            useScreenStore.getState().open({ kind: "variants" });
        })
        .catch(() => {
            useScreenStore.getState().open({ kind: "variants" });
        });
}

/** Show or hide the tab strip. The tabs behind it keep working either way. */
function setTabMode(args: Args): void {
    const value = (args ?? "").trim().toLowerCase();
    const enabled =
        value === "on"
            ? true
            : value === "off"
              ? false
              : !useTabStore.getState().enabled;
    useTabStore.getState().setEnabled(enabled);
    useToastStore
        .getState()
        .show(enabled ? "Session tabs on" : "Session tabs off", 2500);
}

/** A command that only makes sense while the tab strip is on screen. */
function requireTabs(action: () => void): void {
    if (!useTabStore.getState().enabled) {
        useToastStore
            .getState()
            .show("Session tabs are off — /tabs on to use them", 3000);
        return;
    }
    action();
}

// A Map, not an object: ids like "constructor" must not resolve to a
// prototype member.
const COMMAND_TABLE = new Map<string, CommandHandler>([
    ["new", () => openDraftTab()],
    ["close", () => requireTabs(() => closeTab())],
    [
        "reopen",
        () =>
            requireTabs(() => {
                if (!reopenLastClosed()) {
                    useToastStore
                        .getState()
                        .show("No closed tab to reopen", 3000);
                }
            }),
    ],
    ["tabs", (_ctx, args) => setTabMode(args)],
    [
        "clear",
        () => {
            useChatStore.getState().clearMessages();
            const sessionId = useChatStore.getState().sessionId;
            if (sessionId) {
                useCtxStore.getState().clear(sessionId);
            }
        },
    ],
    ["quit", (ctx) => ctx.onExit()],
    ["exit", (ctx) => ctx.onExit()],
    ["sessions", openScreen({ kind: "sessions" })],
    ["sidebar", () => useSidebarStore.getState().toggle()],
    ["connect", openScreen({ kind: "connect-provider" })],
    ["models", openScreen({ kind: "models" })],
    ["agents", openScreen({ kind: "agents" })],
    ["create-agent", openScreen({ kind: "create-agent" })],
    ["delete-agent", openScreen({ kind: "delete-agent" })],
    ["variants", () => openVariants()],
    ["themes", openScreen({ kind: "theme" })],
    ["permissions", openScreen({ kind: "permissions" })],
    ["rewind", openScreen({ kind: "rewind" })],
    ["edit", openScreen({ kind: "edit" })],
    ["stats", openScreen({ kind: "stats" })],
    ["tasks", openScreen({ kind: "tasks" })],
    ["diff", openScreen({ kind: "diff" })],
    ["review", openScreen({ kind: "review" })],
    [
        "pr-comments",
        () => {
            const notice = prCommentsOpenSession();
            if (notice) useToastStore.getState().show(notice, 3000);
        },
    ],
    ["commit", openScreen({ kind: "commit" })],
    ["mcp", openScreen({ kind: "mcp" })],
    ["memory", openScreen({ kind: "memory" })],
    ["init", runWithToast("Init", initMemoryOpenSession)],
    ["fork", runWithToast("Fork", forkOpenSession)],
    [
        "regenerate",
        () => {
            void regenerateLastAnswer();
        },
    ],
    ["compact", runWithToast("Compact", compactOpenSession)],
    ["context", runWithToast("Context", contextOpenSession)],
    [
        "goal",
        (_ctx, args) =>
            runWithToast("Goal", () => goalOpenSession(args))(_ctx, args),
    ],
    [
        "loop",
        (_ctx, args) =>
            runWithToast("Loop", () => loopOpenSession(args))(_ctx, args),
    ],
    [
        "worktree",
        (_ctx, args) =>
            runWithToast("Worktree", async () => worktreeOpenSession(args))(
                _ctx,
                args,
            ),
    ],
    [
        "rename",
        (_ctx, args) =>
            runWithToast("Rename", () => renameOpenSession(args ?? ""))(
                _ctx,
                args,
            ),
    ],
    [
        "export",
        (_ctx, args) =>
            runWithToast("Export", () => exportOpenSession(args ?? ""))(
                _ctx,
                args,
            ),
    ],
    [
        "btw",
        (_ctx, args) => {
            const notice = btwOpenSession(args);
            if (notice) useToastStore.getState().show(notice, 3000);
        },
    ],
    [
        "statusline",
        (_ctx, args) =>
            runWithToast("Statusline", async () =>
                statuslineOpenSession(args ?? ""),
            )(_ctx, args),
    ],
    ["help", openScreen({ kind: "help" })],
]);

/** Run the command behind an id or alias; unknown ids get a toast. */
export function dispatchCommand(
    rawId: string,
    args: Args,
    ctx: CommandContext,
    rawArgs?: string,
): void {
    const id = resolveCommandId(rawId) ?? rawId;
    const run = COMMAND_TABLE.get(id);
    if (!run) {
        const custom = findCustomCommand(id);
        if (custom) {
            const message = expandCustomCommand(
                custom.body,
                rawArgs ?? args ?? "",
            );
            // Plain runChatStream, not submitGoalTurn: a custom command is an
            // ordinary turn, not a goal-tagged one.
            void runChatStream({ message }).catch((err: unknown) => {
                useToastStore
                    .getState()
                    .show(`Custom command failed: ${errorText(err)}`, 4000);
            });
            return;
        }
        const skill = findMenuSkill(id);
        if (!skill) {
            useToastStore
                .getState()
                .show(`Unknown command /${rawId} — nothing sent`, 3000);
            return;
        }
        const raw = rawArgs ?? args ?? "";
        const expanded = expandCustomCommand(skill.body, raw);
        const message =
            expanded === skill.body && raw.trim()
                ? `${expanded}\n\nArguments: ${raw.trim()}`
                : expanded;
        void runChatStream({ message }).catch((err: unknown) => {
            useToastStore
                .getState()
                .show(`Skill command failed: ${errorText(err)}`, 4000);
        });
        return;
    }
    run(ctx, args);
}
