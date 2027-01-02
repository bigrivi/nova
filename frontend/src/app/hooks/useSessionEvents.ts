import { useEffect, useRef } from "react";

import {
    getLastSequence,
    getSessionPlan,
    sessionEventsUrl,
} from "../../lib/nova-api";
import {
    matchingPlan,
    parseSessionFrame,
    type PluginFrame,
} from "../../lib/session-events";
import type { StreamController } from "../../lib/stream-controller";
import {
    nextRunningMap,
    reconcileRunningMap,
} from "../../lib/thread-running";
import { renameThreadTitle } from "../../lib/thread-summary";
import { decideTailOnActive } from "../../lib/thread-tail";
import { useBackgroundTaskStore } from "../../stores/background-task-store";
import { useConversationStore } from "../../stores/conversation-store";
import { usePlanStore } from "../../stores/plan-store";
import { usePluginFrameStore } from "../../stores/plugin-frame-store";
import type { NovaBackgroundTask } from "../../types/nova";

export interface SessionEventsParams {
    controller: StreamController;
    currentThreadIdRef: { current: string };
}

/**
 * Own the single session-events SSE connection: a snapshot of active sessions on
 * connect plus live active/idle deltas as the registry reports them, so a
 * sub-agent auto-wake lights its parent thread instantly. EventSource
 * auto-reconnects and re-sends the snapshot, keeping the map correct.
 *
 * The controller is stable and reads live state internally, so the effect never
 * resubscribes and its dependency list stays honest.
 */
export function useSessionEvents(params: SessionEventsParams): void {
    const { controller, currentThreadIdRef } = params;
    const prevActiveSnapshotRef = useRef(new Set<string>());

    useEffect(() => {
        // Tracked in the closure so pagehide can close it and a later
        // visibility return can reopen exactly one fresh source.
        let source: EventSource | null = null;
        let closedByPageHide = false;

        function applySnapshot(
            active: string[],
            tasks: NovaBackgroundTask[],
            plugins: PluginFrame[],
        ) {
            const seenNow = new Set(active);
            const seenBefore = prevActiveSnapshotRef.current;
            prevActiveSnapshotRef.current = seenNow;
            useConversationStore.getState().setRunningByThread((previous) =>
                reconcileRunningMap(previous, seenNow, seenBefore, (threadId) =>
                    controller.hasLocalStream(threadId),
                ),
            );
            // Tasks are pushed, not polled: this snapshot is the resync point
            // and the "task" frames below keep it current from here on.
            useBackgroundTaskStore.getState().replaceTasks(tasks);
            // Retained plugin frames ride the snapshot the same way tasks do;
            // an old server sends none, which correctly reseeds to empty.
            usePluginFrameStore.getState().replaceRetained(plugins);
            // Plan frames are not replayed on reconnect, so refetch the plan.
            const threadId = currentThreadIdRef.current;
            if (threadId) {
                void getSessionPlan(threadId).then((plan) => {
                    if (currentThreadIdRef.current !== threadId) return;
                    if (plan.steps.length > 0) {
                        usePlanStore.getState().setPlan(plan);
                    } else {
                        usePlanStore.getState().clear();
                    }
                });
            }
        }

        function applyDelta(sessionId: string, state: string) {
            const running = state === "active";
            const snapshot = new Set(prevActiveSnapshotRef.current);
            if (running) {
                snapshot.add(sessionId);
            } else {
                snapshot.delete(sessionId);
            }
            prevActiveSnapshotRef.current = snapshot;
            if (!running && controller.hasLocalStream(sessionId)) {
                return;
            }
            useConversationStore
                .getState()
                .setRunningByThread((previous) =>
                    nextRunningMap(previous, sessionId, running),
                );
            // Edge-trigger the tail off the event itself, not off the
            // running-map boolean: if the light is already on (e.g. the
            // previous turn's local stream hasn't cleaned up yet), the map
            // identity doesn't change and no effect would fire, so a
            // server-initiated turn would never be tailed. Active events for
            // streams this client started itself are consumed lighting-only.
            const decision = decideTailOnActive({
                active: running,
                current: sessionId === currentThreadIdRef.current,
                localStream: controller.hasLocalStream(sessionId),
                ownTurn: controller.consumeOwnActive(sessionId),
            });
            if (decision === "tail-now") {
                void controller.resume(sessionId, getLastSequence(sessionId));
            } else if (decision === "park") {
                // A local stream is still draining: park the tail request for
                // the stream's cleanup to consume. Tailing now would race the
                // open stream; doing nothing would miss the turn entirely.
                controller.parkTail(sessionId);
            }
        }

        function handleMessage(event: MessageEvent) {
            const frame = parseSessionFrame(event.data);
            if (!frame) {
                // Malformed or unactionable frame; the next event corrects state.
                return;
            }
            switch (frame.type) {
                case "snapshot":
                    applySnapshot(frame.active, frame.tasks, frame.plugins);
                    break;
                case "plugin":
                    usePluginFrameStore
                        .getState()
                        .applyPluginFrame(frame);
                    break;
                case "state":
                    applyDelta(frame.sessionId, frame.state);
                    break;
                case "task":
                    // A background task was created or changed status. Pushed
                    // over this stream, so no /api/tasks poll is needed.
                    useBackgroundTaskStore.getState().updateTask(frame.task);
                    break;
                case "title":
                    // The background title job finished. Renaming in place
                    // keeps the sidebar from reordering under the cursor; if
                    // this client missed the frame the next load still picks
                    // the title up from /api/sessions.
                    useConversationStore
                        .getState()
                        .setThreads((previous) =>
                            renameThreadTitle(
                                previous,
                                frame.sessionId,
                                frame.title,
                            ),
                        );
                    break;
                case "plan": {
                    const plan = matchingPlan(
                        frame,
                        currentThreadIdRef.current,
                    );
                    if (plan) usePlanStore.getState().setPlan(plan);
                    break;
                }
            }
        }

        // Single-flight connect: never hold two live sources. The snapshot
        // on (re)connect resyncs tasks/active/plan state.
        function connect() {
            if (source) {
                return;
            }
            const nextSource = new EventSource(sessionEventsUrl());
            nextSource.onmessage = handleMessage;
            source = nextSource;
            closedByPageHide = false;
        }

        connect();

        // Close the stream when the page is hidden or torn down so the backend
        // is not left holding an orphaned SSE connection. A bfcache restore
        // reopens it via the visibility handler below instead of staying dead.
        const handlePageHide = () => {
            if (!source) {
                return;
            }
            source.close();
            source = null;
            closedByPageHide = true;
        };
        window.addEventListener("pagehide", handlePageHide);

        const handleVisibilityChange = () => {
            if (document.visibilityState !== "visible") {
                return;
            }
            if (!closedByPageHide || source) {
                return;
            }
            connect();
        };
        document.addEventListener("visibilitychange", handleVisibilityChange);

        return () => {
            window.removeEventListener("pagehide", handlePageHide);
            document.removeEventListener(
                "visibilitychange",
                handleVisibilityChange,
            );
            source?.close();
            source = null;
        };
    }, [controller, currentThreadIdRef]);
}
