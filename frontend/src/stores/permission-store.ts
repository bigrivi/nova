import { create } from "zustand";

/**
 * Permission mode sent with each turn (`permission_mode` on the request).
 *
 * Mirrors the TUI store: not persisted locally — the server's
 * `permissions.json` is the source of truth and the mode is re-seeded from
 * `GET /api/permissions` on load. Only the three literals below are ever
 * sent; anything else normalizes to "ask" (the server also falls back, but
 * the client must not rely on that).
 */
export type PermissionMode = "ask" | "acceptEdits" | "dontAsk";

export const PERMISSION_MODES: PermissionMode[] = [
    "ask",
    "acceptEdits",
    "dontAsk",
];

export function normalizeMode(
    value: string | null | undefined,
): PermissionMode {
    return value === "acceptEdits" || value === "dontAsk" ? value : "ask";
}

type PermissionStore = {
    mode: PermissionMode;
    /** True once a seed or a user choice has landed; later seeds are no-ops. */
    hydrated: boolean;
    setMode: (mode: PermissionMode) => void;
    seedMode: (mode: string | null | undefined) => void;
};

export const usePermissionStore = create<PermissionStore>()((set, get) => ({
    mode: "ask",
    hydrated: false,
    // A user choice also marks hydration, so a slow seed fetch resolving
    // afterwards cannot override the choice made in this session.
    setMode: (mode) => set({ mode: normalizeMode(mode), hydrated: true }),
    seedMode: (mode) => {
        if (get().hydrated) {
            return;
        }
        set({ mode: normalizeMode(mode), hydrated: true });
    },
}));
