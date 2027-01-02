/**
 * @nova/gui-sdk — types and hooks for GUI plugin subpackages.
 *
 * Workspace package shipped inside the Nova repo (same release train as
 * the host). Plugin gui subpackages import these types so slot names,
 * descriptor shapes, and the plugin-data store stay in lockstep with the
 * host. Phase 1–3 render descriptors through the host component catalog;
 * importing this SDK does not by itself enable browser code execution
 * (see docs/plugins.md "Plugin system v2").
 */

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

/** Default plugin panel slot on the right side of the thread view. */
export const GUI_RIGHT_PANEL_SLOT = "gui-right-panel" as const;

/** Closed host component catalog (Phase 1). Unknown kinds are skipped. */
export const GUI_COMPONENT_CATALOG = ["task-board"] as const;
export type GuiComponentKind = (typeof GUI_COMPONENT_CATALOG)[number];

/**
 * Read retained/live plugin frame data for (pluginId, kind).
 *
 * Hosts implement this against their plugin-frame store; subpackages
 * import the type only and receive the hook from the host loader in
 * Phase 4. Kept structural so this package has zero runtime deps.
 */
export type UsePluginData = <T = unknown>(
    pluginId: string,
    kind: string,
    sessionId?: string | null,
) => T | undefined;
