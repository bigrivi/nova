import { create } from "zustand";

/**
 * The pending `/btw` side question. A store (like the notice store) so the
 * composer's built-in dispatch in `useNovaRuntime` can open the dialog
 * without threading state through the shell.
 */
type BtwStore = {
    sessionId: string | null;
    question: string | null;
    open: (sessionId: string, question: string) => void;
    close: () => void;
};

export const useBtwStore = create<BtwStore>((set) => ({
    sessionId: null,
    question: null,
    open: (sessionId, question) => set({ sessionId, question }),
    close: () => set({ sessionId: null, question: null }),
}));
