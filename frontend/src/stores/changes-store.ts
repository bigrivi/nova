import { create } from "zustand";

/**
 * The session whose changed files `/diff` should show. A store (like the
 * btw/pr-comments stores) so dispatch in `useNovaRuntime` can open the
 * dialog without threading state through the shell.
 */
type ChangesStore = {
    sessionId: string | null;
    open: (sessionId: string) => void;
    close: () => void;
};

export const useChangesStore = create<ChangesStore>((set) => ({
    sessionId: null,
    open: (sessionId) => set({ sessionId }),
    close: () => set({ sessionId: null }),
}));
