/** In-memory TUI plugin host state: slot renderers and dispose callbacks. */
import type { ReactNode } from "react";

import type { TuiSlotMap } from "./types.ts";

type SlotRenderer<K extends keyof TuiSlotMap> = (
    context: TuiSlotMap[K],
) => ReactNode;

const slots = new Map<
    keyof TuiSlotMap,
    (context: TuiSlotMap[keyof TuiSlotMap]) => ReactNode
>();
const disposers: Array<() => void> = [];

/** Register *renderer* for *kind*, replacing any previous renderer. */
export function registerSlot<K extends keyof TuiSlotMap>(
    kind: K,
    renderer: SlotRenderer<K>,
): () => void {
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

/** The current renderer for *kind*, if a plugin registered one. */
export function getSlot<K extends keyof TuiSlotMap>(
    kind: K,
): SlotRenderer<K> | undefined {
    return slots.get(kind) as SlotRenderer<K> | undefined;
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
}
