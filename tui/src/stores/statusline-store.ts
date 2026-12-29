/** Current status bar configuration, shared by StatusBar and /statusline so
 *  a command takes effect without a restart. Hand edits to tui.json are
 *  picked up on the next TUI start, like plugin changes. */
import { create } from "zustand";

import {
    defaultStatuslineConfig,
    loadStatuslineConfig,
    resetStatuslineConfig,
    setStatuslineEnabled,
    type StatuslineConfig,
    type StatuslineConfigOptions,
} from "../lib/statusline-config.ts";

type StatuslineStore = StatuslineConfig & {
    hydrated: boolean;
    hydrate: (opts?: StatuslineConfigOptions) => StatuslineConfig;
    setEnabled: (enabled: boolean, opts?: StatuslineConfigOptions) => string | null;
    reset: (opts?: StatuslineConfigOptions) => string | null;
};

export const useStatuslineStore = create<StatuslineStore>((set) => ({
    ...defaultStatuslineConfig(),
    hydrated: false,
    hydrate: (opts) => {
        const config = loadStatuslineConfig(opts);
        set({ ...config, hydrated: true });
        return config;
    },
    setEnabled: (enabled, opts) => {
        const error = setStatuslineEnabled(enabled, opts);
        if (error !== null) return error;
        set({ enabled, hydrated: true });
        return null;
    },
    reset: (opts) => {
        const error = resetStatuslineConfig(opts);
        if (error !== null) return error;
        set({ ...defaultStatuslineConfig(), hydrated: true });
        return null;
    },
}));
