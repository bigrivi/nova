/** Subagent panel state: which row is selected, active-only filter. */
import { create } from "zustand";
import type { NovaTask } from "../api/types.ts";

type SubagentPanelState = {
    open: boolean;
    selected: number;
    activeOnly: boolean;
    entries: NovaTask[];
    setOpen: (open: boolean) => void;
    openPanel: () => void;
    close: () => void;
    toggle: () => void;
    setSelected: (index: number) => void;
    move: (delta: 1 | -1) => void;
    toggleFilter: () => void;
    setEntries: (tasks: NovaTask[]) => void;
};

export const useSubagentPanelStore = create<SubagentPanelState>((set) => ({
    open: false,
    selected: 0,
    activeOnly: true,
    entries: [],

    setOpen: (open) => set({ open }),
    openPanel: () => set({ open: true }),
    close: () => set({ open: false }),
    toggle: () => set((state) => ({ open: !state.open })),
    setSelected: (index) => set({ selected: Math.max(0, index) }),
    // Down wraps to the top; up on the first row closes the panel.
    move: (delta) =>
        set((state) => {
            if (state.entries.length === 0) return state;
            if (delta === 1) {
                return {
                    selected: (state.selected + 1) % state.entries.length,
                };
            }
            if (state.selected === 0) return { open: false };
            return { selected: state.selected - 1 };
        }),
    toggleFilter: () => set((state) => ({ activeOnly: !state.activeOnly, selected: 0 })),
    setEntries: (tasks) =>
        set((state) => ({
            entries: tasks,
            selected: Math.min(
                state.selected,
                Math.max(0, tasks.length - 1),
            ),
        })),
}));
