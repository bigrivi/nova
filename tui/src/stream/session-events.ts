/** Session-state SSE: tail server-initiated turns (background-task wakes)
 *  for every open tab, and keep tab titles in sync. */
import { sessionEventsUrl } from "../api/nova-api.ts";
import type { NovaTask } from "../api/types.ts";
import { getGoal, type Goal } from "../lib/goal.ts";
import { getLoop, type Loop } from "../lib/loop.ts";
import { getSessionPlan } from "../lib/plan.ts";
import { getChatState, sliceForSession } from "../stores/chat-store.ts";
import { useGoalStore } from "../stores/goal-store.ts";
import { useLoopStore } from "../stores/loop-store.ts";
import { parsePlanWrite, usePlanStore } from "../stores/plan-store.ts";
import { parsePluginFrame, usePluginFrameStore } from "../stores/plugin-frame-store.ts";
import { useTaskStore } from "../stores/task-store.ts";
import { tabForSession, useTabStore } from "../stores/tab-store.ts";
import {
    consumeOwnActive,
    parkTail,
    resumeChatStream,
} from "./chat-stream.ts";

const RECONNECT_DELAY_MS = 2000;

type SessionFrame = {
    type?: unknown;
    session_id?: unknown;
    title?: unknown;
    state?: unknown;
    active?: unknown;
    goal?: unknown;
    loop?: unknown;
    plan?: unknown;
    tasks?: unknown;
    task?: unknown;
    plugin_id?: unknown;
    kind?: unknown;
    data?: unknown;
    plugins?: unknown;
};

function isTaskLike(value: unknown): value is NovaTask {
    return (
        typeof value === "object" &&
        value !== null &&
        !Array.isArray(value) &&
        typeof (value as { task_id?: unknown }).task_id === "string"
    );
}

function tail(sessionId: string, parkWhenBusy: boolean): void {
    const tab = tabForSession(sessionId);
    if (!tab) {
        return;
    }
    const own = consumeOwnActive(sessionId);
    if (own) {
        return;
    }
    if (sliceForSession(sessionId).isStreaming) {
        // Not our active, yet a stream is still draining: the server already
        // started the next turn (goal rounds land back to back). Park it
        // rather than dropping it — the previous version consumed the token
        // first and silenced exactly this case.
        if (parkWhenBusy) {
            parkTail(sessionId);
        }
        return;
    }
    void resumeChatStream(sessionId);
}

/** Re-read the open session's goal: goal frames missed while the event stream
 * was down are never replayed, so the badge would otherwise go stale. */
/** Re-read the open session's loop; loop frames are not replayed either. */
function refreshOpenLoop(): void {
    const sessionId = getChatState().sessionId;
    if (!sessionId) {
        return;
    }
    void getLoop(sessionId).then(
        ({ loop }) => useLoopStore.getState().setLoop(sessionId, loop ?? null),
        () => {
            // A failed refresh keeps the last badge; see refreshOpenGoal.
        },
    );
}

/** Re-read the open session's plan; plan frames are not replayed either. */
function refreshOpenPlan(): void {
    const sessionId = getChatState().sessionId;
    if (!sessionId) {
        return;
    }
    void getSessionPlan(sessionId).then(
        (plan) => {
            if (plan) {
                usePlanStore.getState().setPlan(sessionId, plan);
            }
        },
        () => {
            // A failed refresh keeps the last plan.
        },
    );
}

function refreshOpenGoal(): void {
    const sessionId = getChatState().sessionId;
    if (!sessionId) {
        return;
    }
    void getGoal(sessionId).then(
        ({ goal }) => useGoalStore.getState().setGoal(sessionId, goal),
        () => {
            // A failed refresh keeps the last badge; the next frame or
            // session switch corrects it.
        },
    );
}

/** Apply one decoded SSE frame; exported for tests. Lenient by design:
 * a malformed frame is ignored, never thrown. */
export function handleFrame(frame: SessionFrame): void {
    if (frame.type === "snapshot") {
        // Connect/reconnect snapshot: recover a wake turn that went active
        // while the event stream was down. Already-streaming turns are
        // ignored rather than parked (they are not a new wake).
        const active = Array.isArray(frame.active) ? frame.active : [];
        for (const sessionId of active) {
            if (typeof sessionId === "string") {
                tail(sessionId, false);
            }
        }
        if (Array.isArray(frame.tasks)) {
            useTaskStore
                .getState()
                .replaceTasks(frame.tasks.filter(isTaskLike));
        }
        // Retained plugin frames ride the snapshot; an old server sends
        // none, which correctly reseeds the store to empty.
        usePluginFrameStore.getState().replaceRetained(
            Array.isArray(frame.plugins)
                ? frame.plugins.flatMap((entry) => {
                      const parsed = parsePluginFrame(entry);
                      return parsed ? [parsed] : [];
                  })
                : [],
        );
        refreshOpenGoal();
        refreshOpenLoop();
        refreshOpenPlan();
        return;
    }
    if (frame.type === "plugin") {
        const parsed = parsePluginFrame(frame);
        if (parsed) {
            usePluginFrameStore.getState().applyPluginFrame(parsed);
        }
        return;
    }
    if (frame.type === "task") {
        if (isTaskLike(frame.task)) {
            useTaskStore.getState().upsertTask(frame.task);
        }
        return;
    }
    if (frame.type === "title") {
        const sessionId =
            typeof frame.session_id === "string" ? frame.session_id : "";
        const title = typeof frame.title === "string" ? frame.title : "";
        if (sessionId && title) {
            useTabStore.getState().setTitle(sessionId, title);
        }
        return;
    }
    if (frame.type === "goal") {
        const sessionId =
            typeof frame.session_id === "string" ? frame.session_id : "";
        if (!sessionId) {
            return;
        }
        if (frame.goal === null) {
            useGoalStore.getState().setGoal(sessionId, null);
            return;
        }
        if (typeof frame.goal === "object" && !Array.isArray(frame.goal)) {
            useGoalStore.getState().setGoal(sessionId, frame.goal as Goal);
        }
        return;
    }
    if (frame.type === "loop") {
        const sessionId =
            typeof frame.session_id === "string" ? frame.session_id : "";
        if (!sessionId) {
            return;
        }
        if (frame.loop === null) {
            useLoopStore.getState().setLoop(sessionId, null);
            return;
        }
        if (typeof frame.loop === "object" && !Array.isArray(frame.loop)) {
            useLoopStore.getState().setLoop(sessionId, frame.loop as Loop);
        }
        return;
    }
    if (frame.type === "plan") {
        const sessionId =
            typeof frame.session_id === "string" ? frame.session_id : "";
        if (!sessionId) {
            return;
        }
        if (
            typeof frame.plan !== "object" ||
            frame.plan === null ||
            Array.isArray(frame.plan)
        ) {
            return;
        }
        const plan = parsePlanWrite(frame.plan);
        if (plan) {
            usePlanStore.getState().setPlan(sessionId, plan);
        }
        return;
    }
    if (frame.type !== "state") {
        return;
    }
    const sessionId =
        typeof frame.session_id === "string" ? frame.session_id : "";
    if (!sessionId) {
        return;
    }
    if (frame.state === "active") {
        tail(sessionId, true);
    }
}

function handleRawFrame(frame: string): void {
    const payload = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
    if (!payload) {
        return;
    }
    try {
        handleFrame(JSON.parse(payload) as SessionFrame);
    } catch {
        // Malformed frame; the next event corrects state.
    }
}

/**
 * Subscribe to /api/events and reconnect forever; returns the unsubscribe
 * function. Bun has no global EventSource, so this speaks SSE directly.
 */
export function startSessionEvents(): () => void {
    let stopped = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let abort: AbortController | null = null;

    async function connect(): Promise<void> {
        abort = new AbortController();
        try {
            const response = await fetch(sessionEventsUrl(), {
                signal: abort.signal,
            });
            if (!response.ok || !response.body) {
                throw new Error(`events stream failed: ${response.status}`);
            }
            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = "";
            for (;;) {
                const { done, value } = await reader.read();
                buffer += decoder.decode(value ?? new Uint8Array(), {
                    stream: !done,
                });
                let boundary = buffer.indexOf("\n\n");
                while (boundary !== -1) {
                    const frame = buffer.slice(0, boundary);
                    buffer = buffer.slice(boundary + 2);
                    if (frame) {
                        handleRawFrame(frame);
                    }
                    boundary = buffer.indexOf("\n\n");
                }
                if (done) {
                    return;
                }
            }
        } catch {
            // Connection dropped or aborted; reconnect below unless stopped.
        } finally {
            if (!stopped) {
                retryTimer = setTimeout(
                    () => void connect(),
                    RECONNECT_DELAY_MS,
                );
            }
        }
    }

    void connect();

    return () => {
        stopped = true;
        if (retryTimer) {
            clearTimeout(retryTimer);
        }
        abort?.abort();
    };
}
