import { create } from "zustand";

/**
 * The user message whose rewind dialog is open. A store (like the changes and
 * btw stores) so the message action bar can open the dialog without threading
 * state through the thread.
 */
type RewindStore = {
    sessionId: string | null;
    messageId: string | null;
    /** Message text, used to match a checkpoint when the local id is not the server id. */
    text: string | null;
    open: (sessionId: string, messageId: string, text?: string) => void;
    close: () => void;
};

export const useRewindStore = create<RewindStore>((set) => ({
    sessionId: null,
    messageId: null,
    text: null,
    open: (sessionId, messageId, text) =>
        set({ sessionId, messageId, text: text ?? null }),
    close: () => set({ sessionId: null, messageId: null, text: null }),
}));
