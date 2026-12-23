/** Slash command dispatch: id -> action. Adding a command means adding one
 *  entry here; App.tsx does not need to change. */
import { resolveCommandId } from "../commands.ts";
import type { ComposerCommandHandler } from "../components/Composer.tsx";
import { loadModels } from "../lib/catalog.ts";
import { compactOpenSession } from "../lib/compact-session.ts";
import { goalOpenSession } from "../lib/goal.ts";
import { loopOpenSession } from "../lib/loop.ts";
import { errorText } from "../lib/errors.ts";
import { forkOpenSession } from "../lib/fork-session.ts";
import { renameOpenSession } from "../lib/rename-session.ts";
import { closeTab, openDraftTab, reopenLastClosed } from "../lib/tab-actions.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useCtxStore } from "../stores/ctx-store.ts";
import { useScreenStore, type Screen } from "../stores/screen-store.ts";
import { useSidebarStore } from "../stores/sidebar-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { regenerateLastAnswer } from "../stream/chat-stream.ts";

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
    ["commit", openScreen({ kind: "commit" })],
    ["mcp", openScreen({ kind: "mcp" })],
    ["memory", openScreen({ kind: "memory" })],
    ["fork", runWithToast("Fork", forkOpenSession)],
    [
        "regenerate",
        () => {
            void regenerateLastAnswer();
        },
    ],
    ["compact", runWithToast("Compact", compactOpenSession)],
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
        "rename",
        (_ctx, args) =>
            runWithToast("Rename", () => renameOpenSession(args ?? ""))(
                _ctx,
                args,
            ),
    ],
    ["help", openScreen({ kind: "help" })],
]);

/** Run the command behind an id or alias; unknown ids get a toast. */
export function dispatchCommand(
    rawId: string,
    args: Args,
    ctx: CommandContext,
): void {
    const id = resolveCommandId(rawId) ?? rawId;
    const run = COMMAND_TABLE.get(id);
    if (!run) {
        useToastStore
            .getState()
            .show(`Unknown command /${rawId} — nothing sent`, 3000);
        return;
    }
    run(ctx, args);
}
