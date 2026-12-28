import { create } from "zustand";

/**
 * Which settings section is open. A store (like the btw store) so the
 * command palette can open a specific section without threading a request
 * through the sidebar panel that owns the dialog.
 */
export type SettingsSectionId =
    | "general"
    | "memory"
    | "models"
    | "agents"
    | "mcp"
    | "schedules";

type SettingsStore = {
    section: SettingsSectionId | null;
    requestOpen: (section: SettingsSectionId) => void;
    close: () => void;
};

export const useSettingsStore = create<SettingsStore>((set) => ({
    section: null,
    requestOpen: (section) => set({ section }),
    close: () => set({ section: null }),
}));
