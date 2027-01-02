/** Plugin contributions from GET /api/plugins/contributions.
 *
 *  Phase 1 fetches once at startup. Only descriptors the TUI can render
 *  survive parsing: client both|tui, a known panel slot, and the built-in
 *  "task-board" kind; everything else is skipped silently.
 */
import {
    TUI_COMPOSER_ABOVE_SLOT,
    TUI_SIDEBAR_PANEL_SLOT,
} from "@nova/tui-sdk";
import { createElement } from "react";

import { request } from "../api/client.ts";
import { SubagentBoard } from "../components/SubagentBoard.tsx";
import { registerSlot } from "../plugins/registry.ts";
import type { TuiPanelSlotKind } from "../plugins/types.ts";

export type PluginContribution = {
    plugin: string;
    id: string;
    slot: TuiPanelSlotKind;
    order: number;
    kind: "task-board";
    props: Record<string, unknown>;
};

const PANEL_SLOTS = new Set<string>([
    TUI_SIDEBAR_PANEL_SLOT,
    TUI_COMPOSER_ABOVE_SLOT,
]);
const TUI_CLIENTS = new Set<string>(["both", "tui"]);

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
        if (typeof slot !== "string" || !PANEL_SLOTS.has(slot)) continue;
        if (kind !== "task-board") continue;
        contributions.push({
            plugin,
            id,
            slot: slot as TuiPanelSlotKind,
            order: typeof order === "number" && Number.isFinite(order) ? order : 0,
            kind,
            props:
                props !== null && typeof props === "object" && !Array.isArray(props)
                    ? (props as Record<string, unknown>)
                    : {},
        });
    }
    return contributions;
}

/** Fetch plugin contributions from the backend (once, at startup). */
export async function getPluginContributions(): Promise<PluginContribution[]> {
    return parsePluginContributions(
        await request<unknown>("/api/plugins/contributions"),
    );
}

/** Register built-in renderers for every descriptor the TUI understands. */
export function registerPluginContributions(
    contributions: PluginContribution[],
): Array<() => void> {
    return contributions.map((contribution) =>
        registerSlot(
            contribution.slot,
            (context) =>
                createElement(SubagentBoard, {
                    sessionId: context.sessionId,
                }),
            {
                pluginId: contribution.plugin,
                id: contribution.id,
                order: contribution.order,
            },
        ),
    );
}
