/** TUI plugin host contract.
 *
 *  Mirrors the shape of opencode's TUI plugin API: a plugin module exports
 *  `{ id, tui(api, options) }`, registers render slots, and gets cleanup via
 *  `lifecycle.onDispose`. Nova's host currently exposes one slot (`home_logo`)
 *  which replaces the launch-screen wordmark.
 */
import type { ReactNode } from "react";

import type { Theme } from "../themes/types.ts";

/** Context handed to a slot renderer; the host re-renders on theme change. */
export type TuiSlotContext = {
    theme: Theme;
};

/** Host slots a TUI plugin can fill. */
export type TuiSlotMap = {
    home_logo: TuiSlotContext;
};

/** Slot renderers keyed by slot name. */
export type TuiSlotRegistration = {
    [K in keyof TuiSlotMap]?: (context: TuiSlotMap[K]) => ReactNode;
};

export type TuiPluginApi = {
    slots: {
        /** Replace a host slot with a plugin-rendered node. */
        register: (registration: { slots: TuiSlotRegistration }) => void;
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
