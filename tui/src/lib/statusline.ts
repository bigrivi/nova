/** The /statusline command: show or change the status bar configuration. */
import { useStatuslineStore } from "../stores/statusline-store.ts";
import { loadStatuslineConfig } from "./statusline-config.ts";

export const STATUSLINE_USAGE = "Usage: /statusline [on|off|reset|list]";

/** Run one /statusline invocation and return the line to toast. */
export function statuslineOpenSession(args: string): string {
    const arg = (args ?? "").trim().toLowerCase();
    const store = useStatuslineStore.getState();
    if (arg === "" || arg === "list" || arg === "status") {
        const config = loadStatuslineConfig();
        const items = config.items.length > 0 ? config.items.join(", ") : "(none)";
        return `Status bar: ${config.enabled ? "on" : "off"} · items: ${items}`;
    }
    if (arg === "on" || arg === "off") {
        const error = store.setEnabled(arg === "on");
        if (error !== null) return `Could not update status bar: ${error}`;
        return arg === "on" ? "Status bar shown" : "Status bar hidden";
    }
    if (arg === "reset") {
        const error = store.reset();
        if (error !== null) return `Could not reset status bar: ${error}`;
        return "Status bar reset to defaults";
    }
    return STATUSLINE_USAGE;
}
