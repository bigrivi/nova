import { create } from "zustand";

/**
 * Expansion state for tool blocks.
 *
 * `all` is the ctrl+o global switch and `flipped` remembers blocks the user
 * clicked, so a click expands one block without fighting the global key.
 */
export const useExpandStore = create<{
    all: boolean;
    flipped: Record<string, boolean>;
    toggleAll: () => void;
    toggle: (key: string) => void;
}>((set) => ({
    all: false,
    flipped: {},
    toggleAll: () => set((state) => ({ all: !state.all })),
    toggle: (key) =>
        set((state) => ({
            flipped: { ...state.flipped, [key]: !state.flipped[key] },
        })),
}));

/** Whether one block is expanded, given the global switch and its own flip. */
export function useExpanded(key: string): boolean {
    return useExpandStore((state) => state.all !== (state.flipped[key] ?? false));
}
