import { create } from "zustand";

import type { PluginFrame } from "../lib/session-events";

/** Key for one (plugin, kind, session) retained slot; a null session is "". */
export function pluginFrameKey(
    pluginId: string,
    kind: string,
    sessionId: string | null,
): string {
    return `${pluginId}::${kind}::${sessionId ?? ""}`;
}

type PluginFrameStore = {
    dataByKey: Record<string, unknown>;
    /** Per-key monotonic arrival counter; bumped on every applied frame,
     * even when the payload is identical, so refresh_on subscribers can
     * detect repeated frames by sequence rather than value. */
    seqByKey: Record<string, number>;
    applyPluginFrame: (frame: PluginFrame) => void;
    replaceRetained: (frames: PluginFrame[]) => void;
    clear: () => void;
};

export const usePluginFrameStore = create<PluginFrameStore>((set) => ({
    dataByKey: {},
    seqByKey: {},
    applyPluginFrame: (frame) =>
        set((state) => {
            const key = pluginFrameKey(
                frame.pluginId,
                frame.kind,
                frame.sessionId,
            );
            return {
                dataByKey: { ...state.dataByKey, [key]: frame.data },
                seqByKey: {
                    ...state.seqByKey,
                    [key]: (state.seqByKey[key] ?? 0) + 1,
                },
            };
        }),
    /**
     * Replace everything from the events-stream connect snapshot, which is
     * the server's retained plugin truth. Rebuilding drops frames the server
     * has evicted since the last snapshot.
     */
    replaceRetained: (frames) =>
        set((state) => {
            const dataByKey: Record<string, unknown> = {};
            const seqByKey: Record<string, number> = {};
            for (const frame of frames) {
                const key = pluginFrameKey(
                    frame.pluginId,
                    frame.kind,
                    frame.sessionId,
                );
                dataByKey[key] = frame.data;
                seqByKey[key] = (state.seqByKey[key] ?? 0) + 1;
            }
            return { dataByKey, seqByKey };
        }),
    clear: () => set({ dataByKey: {}, seqByKey: {} }),
}));

/** The latest data published for one (plugin, kind, session), if any. */
export function usePluginData(
    pluginId: string,
    kind: string,
    sessionId: string | null,
): unknown {
    const key = pluginFrameKey(pluginId, kind, sessionId);
    return usePluginFrameStore((state) => state.dataByKey[key]);
}
