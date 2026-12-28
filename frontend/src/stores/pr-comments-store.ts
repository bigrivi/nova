import { create } from "zustand";

/**
 * The session whose PR comments `/pr-comments` should show. A store (like the
 * btw store) so dispatch in `useNovaRuntime` can open the dialog without
 * threading state through the shell.
 */
type PrCommentsStore = {
    sessionId: string | null;
    open: (sessionId: string) => void;
    close: () => void;
};

export const usePrCommentsStore = create<PrCommentsStore>((set) => ({
    sessionId: null,
    open: (sessionId) => set({ sessionId }),
    close: () => set({ sessionId: null }),
}));
