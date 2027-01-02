/** TUI plugin host contract.
 *
 *  Mirrors the shape of opencode's TUI plugin API: a plugin module exports
 *  `{ id, tui(api, options) }`, registers render slots, and gets cleanup via
 *  `lifecycle.onDispose`. The host exposes `home_logo` (single-occupancy,
 *  last-wins) plus the multi-occupancy panel slots `sidebar-panel` and
 *  `composer-above`, whose contributions stack in `(order, plugin)` order.
 */
import type { ReactNode } from "react";

import type { Theme } from "../themes/types.ts";

/** Context handed to a slot renderer; the host re-renders on theme change. */
export type TuiSlotContext = {
    theme: Theme;
};

/** Session context handed to panel slot renderers. */
export type TuiPanelSlotContext = TuiSlotContext & {
    sessionId: string | null;
};

/** Host slots a TUI plugin can fill. */
export type TuiSlotMap = {
    home_logo: TuiSlotContext;
    "sidebar-panel": TuiPanelSlotContext;
    "composer-above": TuiPanelSlotContext;
};

/** Panel slots that hold many contributions at once, stacked in order. */
export type TuiPanelSlotKind = "sidebar-panel" | "composer-above";

/** Slot renderers keyed by slot name. */
export type TuiSlotRegistration = {
    [K in keyof TuiSlotMap]?: (context: TuiSlotMap[K]) => ReactNode;
};

export type TuiPluginApi = {
    slots: {
        /**
         * Register renderers for host slots. *options* applies to panel
         * slots: `order` sorts contributions (ascending, then plugin id)
         * and `id` names the contribution within its slot.
         */
        register: (
            registration: { slots: TuiSlotRegistration },
            options?: { order?: number; id?: string },
        ) => void;
    };
    lifecycle: {
        /** Run *callback* when the plugin is disposed (host shutdown/tests). */
        onDispose: (callback: () => void) => void;
    };
    ui: {
        /** Show a short toast in the TUI. */
        toast: (message: string) => void;
    };
};

export type TuiPluginOptions = Record<string, unknown>;

/** Default export shape of a TUI plugin module (`index.tsx`). */
export type TuiPlugin = {
    id: string;
    tui: (api: TuiPluginApi, options?: unknown) => void | Promise<void>;
};
