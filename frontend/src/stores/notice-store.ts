import { create } from "zustand";

/**
 * The app's single transient notice line (a lightweight toast). There is no
 * toast library in the app; this mirrors the sidebar's local toast, lifted
 * into a store so non-component code (the composer's built-in slash
 * commands) can surface goal/loop/compact/context results and the backend's
 * refusal `detail` verbatim.
 */
type NoticeStore = {
    message: string | null;
    show: (message: string) => void;
    clear: () => void;
};

export const useNoticeStore = create<NoticeStore>((set) => ({
    message: null,
    show: (message) => set({ message }),
    clear: () => set({ message: null }),
}));
