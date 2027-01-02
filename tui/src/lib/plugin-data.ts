/** Data fetching for generic plugin panels: proxy route, session, refresh.
 *
 *  Routes are plugin-relative ("/items/{item_id}/done"); the full path is
 *  /api/plugins/<plugin><route> with session_id appended. A plugin frame
 *  whose kind matches data.refresh_on for this plugin triggers a refetch.
 */
import { useCallback, useEffect, useState } from "react";

import { request } from "../api/client.ts";
import { errorText, logWarn } from "./errors.ts";
import { usePluginFrameStore } from "../stores/plugin-frame-store.ts";
import type {
    PluginContributionAction,
    PluginContributionData,
} from "./contributions.ts";

/** Append session_id with ? or & depending on an existing query string. */
export function withSessionId(path: string, sessionId: string | null): string {
    if (sessionId === null || sessionId === "") return path;
    const sep = path.includes("?") ? "&" : "?";
    return `${path}${sep}session_id=${encodeURIComponent(sessionId)}`;
}

/** Full proxy path for a plugin-relative route (before session_id). */
export function pluginProxyPath(plugin: string, route: string): string {
    const suffix = route.startsWith("/") ? route : `/${route}`;
    return `/api/plugins/${plugin}${suffix}`;
}

/** Substitute {name} placeholders from *item* (item_id maps to item.id). */
export function substituteRouteParams(
    route: string,
    item: Record<string, unknown>,
): string {
    return route.replace(/\{(\w+)\}/g, (_match, name: string) => {
        const key =
            name === "item_id" && item.id !== undefined ? "id" : name;
        const value = item[key];
        return value === undefined || value === null
            ? _match
            : encodeURIComponent(String(value));
    });
}

/** Proxy path for *route* under *plugin*, with params and session_id. */
export function pluginRoute(
    plugin: string,
    route: string,
    sessionId: string | null,
    item?: Record<string, unknown>,
): string {
    const resolved = item ? substituteRouteParams(route, item) : route;
    return withSessionId(pluginProxyPath(plugin, resolved), sessionId);
}

export type PluginDataState = {
    payload: unknown;
    loading: boolean;
    error: string | null;
    refetch: () => void;
};

/** Fetch *data.route* once, refetching on refresh_on frames and refetch(). */
export function usePluginContributionData(
    plugin: string,
    data: PluginContributionData | undefined,
    sessionId: string | null,
): PluginDataState {
    const route = data?.route;
    const refreshOn = data?.refresh_on;
    const [payload, setPayload] = useState<unknown>(undefined);
    const [loading, setLoading] = useState<boolean>(route !== undefined);
    const [error, setError] = useState<string | null>(null);
    const [tick, setTick] = useState(0);
    const refetch = useCallback(() => setTick((t) => t + 1), []);

    useEffect(() => {
        if (!refreshOn) return;
        const prefix = `${plugin}::${refreshOn}::`;
        return usePluginFrameStore.subscribe((state, prev) => {
            // Compare arrival counters, not payloads: an identical-payload
            // refresh frame must still refetch.
            const changed = Object.keys(state.seqByKey).some(
                (key) =>
                    key.startsWith(prefix) &&
                    state.seqByKey[key] !== prev.seqByKey[key],
            );
            if (changed) refetch();
        });
    }, [plugin, refreshOn, refetch]);

    useEffect(() => {
        if (route === undefined) {
            setLoading(false);
            return;
        }
        let cancelled = false;
        setLoading(true);
        setError(null);
        void request<unknown>(pluginRoute(plugin, route, sessionId))
            .then((next) => {
                if (!cancelled) {
                    setPayload(next);
                    setLoading(false);
                }
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    logWarn("loading plugin panel data failed", err);
                    setError(errorText(err));
                    setLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [plugin, route, sessionId, tick]);

    return { payload, loading, error, refetch };
}

/** Run one item action through the proxy, then refetch the panel data. */
export async function executePluginAction(
    plugin: string,
    action: PluginContributionAction,
    item: Record<string, unknown>,
    sessionId: string | null,
): Promise<void> {
    await request<unknown>(
        pluginRoute(plugin, action.route, sessionId, item),
        { method: (action.method || "GET").toUpperCase() },
    );
}
