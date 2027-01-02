/** In-memory TUI plugin host state: slot renderers and dispose callbacks. */
import { Fragment, createElement, type ReactNode } from "react";

import type { TuiPanelSlotKind, TuiSlotMap } from "./types.ts";

type SlotRenderer<K extends keyof TuiSlotMap> = (
    context: TuiSlotMap[K],
) => ReactNode;

export type RegisterSlotOptions = {
    /** Owning plugin id; panel order ties break on it ascending. */
    pluginId?: string;
    /** Contribution id within a panel slot; defaults to the plugin id. */
    id?: string;
    /** Panel stacking order, ascending; defaults to 0. */
    order?: number;
};

export type PanelSlotEntry = {
    id: string;
    pluginId: string;
    order: number;
    renderer: SlotRenderer<TuiPanelSlotKind>;
};

const PANEL_SLOTS = new Set<string>(["sidebar-panel", "composer-above"]);

const slots = new Map<
    keyof TuiSlotMap,
    (context: TuiSlotMap[keyof TuiSlotMap]) => ReactNode
>();
const panels = new Map<TuiPanelSlotKind, Map<string, PanelSlotEntry>>();
const disposers: Array<() => void> = [];

function isPanelSlot(kind: keyof TuiSlotMap): kind is TuiPanelSlotKind {
    return PANEL_SLOTS.has(kind);
}

/** Panel entries for *kind*, ordered by (order asc, plugin id asc, id asc). */
export function listPanelSlots(kind: TuiPanelSlotKind): PanelSlotEntry[] {
    return [...(panels.get(kind)?.values() ?? [])].sort(
        (a, b) =>
            a.order - b.order ||
            (a.pluginId < b.pluginId ? -1 : a.pluginId > b.pluginId ? 1 : 0) ||
            (a.id < b.id ? -1 : a.id > b.id ? 1 : 0),
    );
}

/**
 * Register *renderer* for *kind*, returning an unregister closure.
 *
 * Single-occupancy slots (`home_logo`) are last-wins. Panel slots stack:
 * a contribution whose id is already present in the slot is disabled
 * (its unregister is a no-op) and logged, so the first registration wins.
 */
export function registerSlot<K extends keyof TuiSlotMap>(
    kind: K,
    renderer: SlotRenderer<K>,
    options: RegisterSlotOptions = {},
): () => void {
    if (!isPanelSlot(kind)) {
        slots.set(
            kind,
            renderer as (context: TuiSlotMap[keyof TuiSlotMap]) => ReactNode,
        );
        return () => {
            if (slots.get(kind) === renderer) {
                slots.delete(kind);
            }
        };
    }
    const pluginId = options.pluginId ?? "anonymous";
    const id = options.id ?? pluginId;
    let byId = panels.get(kind);
    if (!byId) {
        byId = new Map();
        panels.set(kind, byId);
    }
    if (byId.has(id)) {
        console.warn(
            `[tui plugin] duplicate ${kind} panel id "${id}" from plugin "${pluginId}" ignored`,
        );
        return () => {};
    }
    const entry: PanelSlotEntry = {
        id,
        pluginId,
        order: options.order ?? 0,
        renderer: renderer as SlotRenderer<TuiPanelSlotKind>,
    };
    byId.set(id, entry);
    return () => {
        if (byId.get(id) === entry) {
            byId.delete(id);
        }
    };
}

/** The current renderer for *kind*, if a plugin registered one. */
export function getSlot<K extends keyof TuiSlotMap>(
    kind: K,
): SlotRenderer<K> | undefined {
    return slots.get(kind) as SlotRenderer<K> | undefined;
}

/**
 * Render every panel contribution for *kind* in stack order.
 *
 * A throwing renderer is isolated: it is logged and contributes nothing,
 * so one broken plugin cannot blank the slot for the others.
 */
export function renderPanelSlots<K extends TuiPanelSlotKind>(
    kind: K,
    context: TuiSlotMap[K],
): ReactNode[] {
    const nodes: ReactNode[] = [];
    for (const entry of listPanelSlots(kind)) {
        let node: ReactNode;
        try {
            node = entry.renderer(context as TuiSlotMap[TuiPanelSlotKind]);
        } catch (error: unknown) {
            console.error(
                `[tui plugin] ${kind} slot "${entry.id}" failed: ${error instanceof Error ? error.message : String(error)}`,
            );
            continue;
        }
        nodes.push(createElement(Fragment, { key: entry.id }, node));
    }
    return nodes;
}

/** Queue *callback* to run when plugins are disposed. */
export function registerDisposer(callback: () => void): void {
    disposers.push(callback);
}

/** Run every queued disposer once, logging failures, then forget them. */
export function disposeTuiPlugins(): void {
    const pending = disposers.splice(0, disposers.length);
    for (const dispose of pending) {
        try {
            dispose();
        } catch (error: unknown) {
            console.warn(
                `[tui plugin] disposer failed: ${error instanceof Error ? error.message : String(error)}`,
            );
        }
    }
}

/** Clear all slots and disposers (running disposers first); for tests. */
export function resetTuiHost(): void {
    disposeTuiPlugins();
    slots.clear();
    panels.clear();
}
