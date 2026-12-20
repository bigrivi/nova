/** Whether the session panel is open.
 *
 *  The presentation is not stored: it follows the terminal width, so the same
 *  panel docks on a wide terminal and takes the screen on a narrow one.
 */
import { create } from "zustand";
import { SIDEBAR_DOCK_MIN_WIDTH } from "../components/sidebar/layout.ts";
import { useToastStore } from "./toast-store.ts";

type SidebarState = {
    open: boolean;
    /** Last measured terminal width; 0 before the first layout pass (tests). */
    width: number;
    setWidth: (width: number) => void;
    toggle: () => void;
    /** Toggle, refusing to open when the terminal has no room to dock it. */
    toggleAt: (width: number) => void;
    setOpen: (open: boolean) => void;
};

export const useSidebarStore = create<SidebarState>((set, get) => ({
    open: false,
    width: 0,
    setWidth: (width) => set((state) => (state.width === width ? state : { width })),
    toggle: () => set((state) => ({ open: !state.open })),
    toggleAt: (width) => {
        if (get().open) {
            set({ open: false });
            return;
        }
        if (width > 0 && width < SIDEBAR_DOCK_MIN_WIDTH) {
            useToastStore
                .getState()
                .show(
                    `Sidebar needs at least ${SIDEBAR_DOCK_MIN_WIDTH} columns`,
                    3000,
                );
            return;
        }
        set({ open: true });
    },
    setOpen: (open) => set({ open }),
}));
