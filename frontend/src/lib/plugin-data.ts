/**
 * Data fetching for generic plugin panels: proxy route, session, refresh.
 *
 * Routes are plugin-relative ("/items/{item_id}/done"); the full path is
 * /api/plugins/<plugin><route> with session_id appended. A plugin frame
 * whose kind matches data.refresh_on for this plugin triggers a refetch.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { usePluginFrameStore } from "../stores/plugin-frame-store";
import type {
    NovaPluginContribution,
    NovaPluginContributionAction,
} from "../types/nova";
import { apiFetch } from "./nova-api";

/** Append session_id with ? or & depending on an existing query string. */
export function withSessionId(
    path: string,
    sessionId: string | null,
): string {
    if (!sessionId) return path;
    const sep = path.includes("?") ? "&" : "?";
    return `${path}${sep}session_id=${encodeURIComponent(sessionId)}`;
}

/** Full proxy path for a plugin-relative route (before session_id). */
export function pluginProxyPath(plugin: string, route: string): string {
    const suffix = route.startsWith("/") ? route : `/${route}`;
    return `/api/plugins/${plugin}${suffix}`;
}

/** Substitute {name} placeholders; {item_id} maps to item.id. */
export function substituteRouteParams(
    route: string,
    item: Record<string, unknown>,
): string {
    return route.replace(/\{(\w+)\}/g, (match, name: string) => {
        const key =
            name === "item_id" && item.id !== undefined ? "id" : name;
        const value = item[key];
        return value === undefined || value === null
            ? match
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

export type PluginContributionDataState = {
    status: "loading" | "ready" | "error";
    data: unknown;
    error: string | null;
    refetch: () => void;
    runAction: (
        action: NovaPluginContributionAction,
        item?: Record<string, unknown>,
    ) => Promise<void>;
};

/** Fetch *descriptor.data.route* once, refetching on refresh_on frames. */
export function usePluginContributionData(
    descriptor: NovaPluginContribution,
    sessionId: string | null,
): PluginContributionDataState {
    const plugin = descriptor.plugin;
    const route = descriptor.data?.route;
    const refreshOn = descriptor.data?.refresh_on;
    const [data, setData] = useState<unknown>(undefined);
    const [loading, setLoading] = useState<boolean>(route !== undefined);
    const [error, setError] = useState<string | null>(null);
    const [tick, setTick] = useState(0);
    const refetch = useCallback(() => setTick((t) => t + 1), []);
    const sessionRef = useRef(sessionId);
    sessionRef.current = sessionId;

    useEffect(() => {
        if (!refreshOn) return;
        const prefix = `${plugin}::${refreshOn}::`;
        return usePluginFrameStore.subscribe((state, prev) => {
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
        void (async () => {
            const response = await apiFetch(
                pluginRoute(plugin, route, sessionId),
            );
            if (!response.ok) {
                throw new Error(
                    `Request failed with status ${response.status}`,
                );
            }
            return (await response.json()) as unknown;
        })()
            .then((next) => {
                if (!cancelled) {
                    setData(next);
                    setLoading(false);
                }
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setError(
                        err instanceof Error ? err.message : String(err),
                    );
                    setLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [plugin, route, sessionId, tick]);

    const runAction = useCallback(
        async (
            action: NovaPluginContributionAction,
            item?: Record<string, unknown>,
        ): Promise<void> => {
            const scopedItem = action.scope === "item" ? item : undefined;
            const response = await apiFetch(
                pluginRoute(plugin, action.route, sessionRef.current, scopedItem),
                { method: (action.method || "GET").toUpperCase() },
            );
            if (!response.ok) {
                throw new Error(
                    `Request failed with status ${response.status}`,
                );
            }
            refetch();
        },
        [plugin, refetch],
    );

    const status =
        error !== null && data === undefined
            ? "error"
            : loading && data === undefined
              ? "loading"
              : "ready";
    return { status, data, error, refetch, runAction };
}
