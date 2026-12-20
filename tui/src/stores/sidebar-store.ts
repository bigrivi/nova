/** Whether the session panel is open.
 *
 *  The presentation is not stored: it follows the terminal width, so the same
 *  panel docks on a wide terminal and takes the screen on a narrow one. */
import { create } from "zustand";

type SidebarStore = {
    open: boolean;
    /** False while the terminal is too narrow to dock the panel beside chat. */
    docked: boolean;
    setDocked: (docked: boolean) => void;
    toggle: () => void;
    setOpen: (open: boolean) => void;
};

export const useSidebarStore = create<SidebarStore>((set) => ({
    open: false,
    docked: true,
    setDocked: (docked) =>
        set((state) => (state.docked === docked ? state : { docked })),
    toggle: () => set((state) => ({ open: !state.open })),
    setOpen: (open) => set({ open }),
}));
