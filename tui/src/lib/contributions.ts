/** Plugin contributions from GET /api/plugins/contributions.
 *
 *  Only descriptors the TUI can render survive parsing: client both|tui, a
 *  known panel slot (the logical "side-panel" maps to sidebar-panel), and a
 *  known kind (task-board, list, key-value, markdown). Malformed data or
 *  actions entries are dropped without dropping the contribution.
 */
import {
    TUI_COMPOSER_ABOVE_SLOT,
    TUI_SIDEBAR_PANEL_SLOT,
} from "@nova/tui-sdk";
import { createElement } from "react";

import { request } from "../api/client.ts";
import { SubagentBoard } from "../components/SubagentBoard.tsx";
import { PluginKeyValuePanel } from "../components/PluginKeyValuePanel.tsx";
import { PluginListPanel } from "../components/PluginListPanel.tsx";
import { PluginMarkdownPanel } from "../components/PluginMarkdownPanel.tsx";
import { registerSlot } from "../plugins/registry.ts";
import type { TuiPanelSlotKind } from "../plugins/types.ts";
import { usePluginFrameStore } from "../stores/plugin-frame-store.ts";

export type PluginContributionData = {
    route: string;
    refresh_on?: string;
};

export type PluginContributionAction = {
    id: string;
    label: string;
    route: string;
    method: string;
    scope?: string;
};

export type PluginContributionKind =
    | "task-board"
    | "list"
    | "key-value"
    | "markdown";

export type PluginContribution = {
    plugin: string;
    id: string;
    slot: TuiPanelSlotKind;
    order: number;
    kind: PluginContributionKind;
    props: Record<string, unknown>;
    data?: PluginContributionData;
    actions?: PluginContributionAction[];
};

const PANEL_SLOTS = new Map<string, TuiPanelSlotKind>([
    [TUI_SIDEBAR_PANEL_SLOT, TUI_SIDEBAR_PANEL_SLOT],
    [TUI_COMPOSER_ABOVE_SLOT, TUI_COMPOSER_ABOVE_SLOT],
    ["side-panel", TUI_SIDEBAR_PANEL_SLOT],
]);
const TUI_CLIENTS = new Set<string>(["both", "tui"]);
const KINDS = new Set<string>(["task-board", "list", "key-value", "markdown"]);

function parseData(raw: unknown): PluginContributionData | undefined {
    if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
        return undefined;
    }
    const record = raw as Record<string, unknown>;
    if (typeof record.route !== "string" || !record.route) return undefined;
    const data: PluginContributionData = { route: record.route };
    if (typeof record.refresh_on === "string" && record.refresh_on) {
        data.refresh_on = record.refresh_on;
    }
    return data;
}

function parseActions(raw: unknown): PluginContributionAction[] | undefined {
    if (!Array.isArray(raw)) return undefined;
    const actions: PluginContributionAction[] = [];
    for (const entry of raw) {
        if (entry === null || typeof entry !== "object" || Array.isArray(entry)) {
            continue;
        }
        const record = entry as Record<string, unknown>;
        if (
            typeof record.id !== "string" || !record.id ||
            typeof record.label !== "string" || !record.label ||
            typeof record.route !== "string" || !record.route ||
            typeof record.method !== "string" || !record.method
        ) {
            continue;
        }
        const action: PluginContributionAction = {
            id: record.id,
            label: record.label,
            route: record.route,
            method: record.method,
            ...(typeof record.scope === "string" ? { scope: record.scope } : {}),
        };
        actions.push(action);
    }
    return actions.length > 0 ? actions : undefined;
}

/** Usable TUI contributions from a raw payload, unknown entries dropped. */
export function parsePluginContributions(raw: unknown): PluginContribution[] {
    if (raw === null || typeof raw !== "object") return [];
    const items = (raw as { items?: unknown }).items;
    if (!Array.isArray(items)) return [];
    const contributions: PluginContribution[] = [];
    for (const item of items) {
        if (item === null || typeof item !== "object") continue;
        const record = item as Record<string, unknown>;
        const { plugin, id, client, slot, order, kind, props } = record;
        if (typeof plugin !== "string" || !plugin) continue;
        if (typeof id !== "string" || !id) continue;
        if (typeof client !== "string" || !TUI_CLIENTS.has(client)) continue;
        if (typeof slot !== "string") continue;
        const panelSlot = PANEL_SLOTS.get(slot);
        if (panelSlot === undefined) continue;
        if (typeof kind !== "string" || !KINDS.has(kind)) continue;
        const data = parseData(record.data);
        const actions = parseActions(record.actions);
        contributions.push({
            plugin,
            id,
            slot: panelSlot,
            order: typeof order === "number" && Number.isFinite(order) ? order : 0,
            kind: kind as PluginContributionKind,
            props:
                props !== null && typeof props === "object" && !Array.isArray(props)
                    ? (props as Record<string, unknown>)
                    : {},
            ...(data ? { data } : {}),
            ...(actions ? { actions } : {}),
        });
    }
    return contributions;
}

/** Fetch plugin contributions from the backend. */
export async function getPluginContributions(): Promise<PluginContribution[]> {
    return parsePluginContributions(
        await request<unknown>("/api/plugins/contributions"),
    );
}

/** Register built-in renderers for every descriptor the TUI understands. */
export function registerPluginContributions(
    contributions: PluginContribution[],
): Array<() => void> {
    return contributions.map((contribution) => {
        const title =
            typeof contribution.props.title === "string"
                ? contribution.props.title
                : contribution.id;
        return registerSlot(
            contribution.slot,
            (context) => {
                if (contribution.kind === "task-board") {
                    return createElement(SubagentBoard, {
                        sessionId: context.sessionId,
                    });
                }
                const shared = {
                    plugin: contribution.plugin,
                    title,
                    data: contribution.data,
                    actions: contribution.actions,
                    sessionId: context.sessionId,
                };
                if (contribution.kind === "list") {
                    return createElement(PluginListPanel, shared);
                }
                if (contribution.kind === "key-value") {
                    return createElement(PluginKeyValuePanel, shared);
                }
                return createElement(PluginMarkdownPanel, {
                    ...shared,
                    text:
                        typeof contribution.props.text === "string"
                            ? contribution.props.text
                            : undefined,
                });
            },
            {
                pluginId: contribution.plugin,
                id: contribution.id,
                order: contribution.order,
            },
        );
    });
}

// Panels registered through the descriptor path only; a refresh replaces
// exactly this set and never touches code-registered (registerSlot) panels.
let descriptorDisposers: Array<() => void> = [];

/**
 * Refetch contributions and replace the descriptor-registered set.
 *
 * On fetch failure the last good set stays registered. Returns whether the
 * set was replaced.
 */
export async function refreshPluginContributions(
    fetcher: () => Promise<PluginContribution[]> = getPluginContributions,
): Promise<boolean> {
    let contributions: PluginContribution[];
    try {
        contributions = await fetcher();
    } catch (error: unknown) {
        console.error(
            `[tui plugin] contributions refresh failed: ${error instanceof Error ? error.message : String(error)}`,
        );
        return false;
    }
    for (const dispose of descriptorDisposers) dispose();
    descriptorDisposers = registerPluginContributions(contributions);
    return true;
}

/**
 * Refresh contributions whenever a `nova` `contributions-changed` plugin
 * frame arrives (any session). Returns the unsubscribe function.
 */
export function subscribeToContributionChanges(
    fetcher: () => Promise<PluginContribution[]> = getPluginContributions,
): () => void {
    const prefix = "nova::contributions-changed::";
    return usePluginFrameStore.subscribe((state, prev) => {
        // Compare arrival counters, not payloads, like plugin-data refresh.
        const changed = Object.keys(state.seqByKey).some(
            (key) =>
                key.startsWith(prefix) &&
                state.seqByKey[key] !== prev.seqByKey[key],
        );
        if (changed) void refreshPluginContributions(fetcher);
    });
}
