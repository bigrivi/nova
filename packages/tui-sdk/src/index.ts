/**
 * @nova/tui-sdk — types for TUI plugin subpackages.
 *
 * Workspace package shipped inside the Nova repo (same release train as
 * the host). TUI plugin subpackages import these types so slot names and
 * panel contexts stay in lockstep with the host registry
 * (tui/src/plugins). TUI plugins run in-process on the user's machine,
 * so — unlike the GUI — code entrypoints are a Phase 4 opt-in only.
 */

/** Panel slots a TUI plugin may claim (Phase 1 set). */
export const TUI_SIDEBAR_PANEL_SLOT = "sidebar-panel" as const;
export const TUI_COMPOSER_ABOVE_SLOT = "composer-above" as const;

/** Context handed to panel renderers by the host. */
export type TuiPanelSlotContext = {
    sessionId: string | null;
};

/** Descriptor served by GET /api/plugins/contributions (wire shape). */
export type PluginContribution = {
    plugin: string;
    id: string;
    client: "both" | "gui" | "tui";
    slot: string;
    order: number;
    kind: string;
    props?: Record<string, unknown>;
};

/** Closed host component catalog (Phase 1). Unknown kinds are skipped. */
export const TUI_COMPONENT_CATALOG = ["task-board"] as const;
export type TuiComponentKind = (typeof TUI_COMPONENT_CATALOG)[number];
