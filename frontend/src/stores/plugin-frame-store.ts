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
    applyPluginFrame: (frame: PluginFrame) => void;
    replaceRetained: (frames: PluginFrame[]) => void;
    clear: () => void;
};

export const usePluginFrameStore = create<PluginFrameStore>((set) => ({
    dataByKey: {},
    applyPluginFrame: (frame) =>
        set((state) => ({
            dataByKey: {
                ...state.dataByKey,
                [pluginFrameKey(frame.pluginId, frame.kind, frame.sessionId)]:
                    frame.data,
            },
        })),
    /**
     * Replace everything from the events-stream connect snapshot, which is
     * the server's retained plugin truth. Rebuilding drops frames the server
     * has evicted since the last snapshot.
     */
    replaceRetained: (frames) =>
        set(() => {
            const dataByKey: Record<string, unknown> = {};
            for (const frame of frames) {
                dataByKey[
                    pluginFrameKey(frame.pluginId, frame.kind, frame.sessionId)
                ] = frame.data;
            }
            return { dataByKey };
        }),
    clear: () => set({ dataByKey: {} }),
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
