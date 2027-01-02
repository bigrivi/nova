/** Plugin-published data pushed over /api/events (snapshot + plugin frames).
 *
 *  Keyed by (plugin, kind, session); a null session is stored under "".
 *  Replacing from the connect snapshot keeps the server's retained truth,
 *  like the task store; live `plugin` frames upsert one entry at a time.
 */
import { create } from "zustand";

export type PluginFrame = {
    type: "plugin";
    pluginId: string;
    kind: string;
    sessionId: string | null;
    data: unknown;
};

/** Key for one (plugin, kind, session) retained slot; a null session is "". */
export function pluginFrameKey(
    pluginId: string,
    kind: string,
    sessionId: string | null,
): string {
    return `${pluginId}::${kind}::${sessionId ?? ""}`;
}

/**
 * Decode one raw plugin frame (a live `plugin` event or a retained entry in
 * a snapshot's `plugins` array) into a typed frame, or null when malformed:
 * `plugin_id`/`kind` must be strings and `session_id` a string, null, or
 * absent. `data` passes through; an absent `data` normalizes to null.
 * Retained entries may omit `type`; live frames reach this only after the
 * caller dispatched on type "plugin".
 */
export function parsePluginFrame(raw: unknown): PluginFrame | null {
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
        return null;
    }
    const frame = raw as Record<string, unknown>;
    if (
        (frame.type !== undefined && frame.type !== "plugin") ||
        typeof frame.plugin_id !== "string" ||
        typeof frame.kind !== "string"
    ) {
        return null;
    }
    if (
        frame.session_id !== undefined &&
        frame.session_id !== null &&
        typeof frame.session_id !== "string"
    ) {
        return null;
    }
    return {
        type: "plugin",
        pluginId: frame.plugin_id,
        kind: frame.kind,
        sessionId:
            typeof frame.session_id === "string" ? frame.session_id : null,
        data: frame.data === undefined ? null : frame.data,
    };
}

export type PluginFrameState = {
    dataByKey: Record<string, unknown>;
    /** Per-key arrival counter, bumped on every frame even if data is identical. */
    seqByKey: Record<string, number>;
    applyPluginFrame: (frame: PluginFrame) => void;
    replaceRetained: (frames: PluginFrame[]) => void;
    clear: () => void;
};

export const usePluginFrameStore = create<PluginFrameState>((set) => ({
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
                seqByKey[key] = (seqByKey[key] ?? state.seqByKey[key] ?? 0) + 1;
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
