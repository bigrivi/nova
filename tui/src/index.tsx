/** Nova TUI entry: start or reuse the backend → create the renderer → render App → exit (backend keeps running) */
import { CliRenderEvents, createCliRenderer } from "@opentui/core";
import { createRoot } from "@opentui/react";
import { useToastStore } from "./stores/toast-store.ts";
import { join } from "node:path";
import { startBackend, takeBackendStartupError } from "./backend.ts";
import { App } from "./components/App.tsx";
import { AppProvider } from "./context/app.tsx";
import { registerExtraParsers } from "./tree-sitter.ts";
import { WORKSPACE_DIR } from "./workspace.ts";
import {
    hydrateTabs,
    installTabPersistence,
} from "./lib/tab-persistence.ts";
import { ensureStartupDraft } from "./lib/tab-actions.ts";
import { hydrateInputHistory } from "./lib/input-history.ts";
import {
    flushComposerDrafts,
    hydrateComposerDrafts,
} from "./lib/composer-drafts.ts";
import { disposeCodeEntrypoints } from "./lib/code-entrypoints.ts";
import {
    refreshPluginContributions,
    subscribeToContributionChanges,
} from "./lib/contributions.ts";
import { loadTuiPlugins } from "./plugins/loader.ts";
import { disposeTuiPlugins } from "./plugins/registry.ts";

if (!process.env.OTUI_ASSET_ROOT) {
    process.env.OTUI_ASSET_ROOT = join(import.meta.dir, "..", "node_modules");
}

registerExtraParsers();

let exiting = false;

async function exitApp(): Promise<void> {
    if (exiting) {
        return;
    }
    exiting = true;
    flushComposerDrafts();
    disposeCodeEntrypoints();
    disposeTuiPlugins();
    try {
        if (renderer && !renderer.isDestroyed) {
            renderer.destroy();
            await Promise.race([
                renderer.closed,
                new Promise((resolve) => setTimeout(resolve, 1000)),
            ]);
        }
    } catch {
        // ignore renderer shutdown errors
    }
    // The backend is intentionally left running so a later `nova tui`
    // (or another terminal) can reuse it instead of restarting it.
    process.exit(0);
}

let renderer: Awaited<ReturnType<typeof createCliRenderer>> | null = null;

async function main(): Promise<void> {
    if (process.env.NOVA_TUI_BACKEND) {
        await startBackend();
    }

    // Restore the tabs, prompt history, and drafts for this workspace before
    // the first frame, then persist every later change.
    hydrateTabs(WORKSPACE_DIR);
    installTabPersistence(WORKSPACE_DIR);
    // opencode starts on a fresh session tab, so the launch screen is a tab the
    // user can leave or type into, not a mode without one.
    ensureStartupDraft();
    hydrateInputHistory();
    hydrateComposerDrafts();

    // Plugins fill slots (e.g. home_logo) before the first frame; a broken
    // plugin must never stop the TUI from starting.
    let pluginErrors: string[] = [];
    try {
        pluginErrors = (await loadTuiPlugins()).errors;
        if (pluginErrors.length > 0) {
            console.error(`[tui plugin] ${pluginErrors.join("; ")}`);
        }
    } catch (err: unknown) {
        console.error(
            `[tui plugin] load failed: ${err instanceof Error ? err.message : String(err)}`,
        );
    }

    // Descriptor contributions (e.g. a task-board panel) register their
    // built-in renderers here, code entrypoints load from the same fetch,
    // and both refresh on contributions-changed frames; a missing endpoint
    // is not fatal, and fetch failures keep the last set.
    await refreshPluginContributions();
    subscribeToContributionChanges();

    // The Composer/Filter inputs own focus; clicking a scrollbox or a message
    // must not steal it, otherwise typing stops after a wheel/selection.
    renderer = await createCliRenderer({ exitOnCtrlC: false, autoFocus: false });
    renderer.on(CliRenderEvents.SELECTION, (selection) => {
        if (selection.isDragging) return;
        const text = selection.getSelectedText();
        if (!text?.trim()) return;
        renderer!.clearSelection();
        const ok = renderer!.copyToClipboardOSC52(text);
        if (ok) useToastStore.getState().show("Copied to clipboard");
    });
    createRoot(renderer).render(<AppProvider><App onExit={() => void exitApp()} /></AppProvider>);
    renderer.start();
    // After the first frame, so the toast does not race startup rendering.
    if (pluginErrors.length > 0) {
        useToastStore.getState().show(
            `TUI plugin${pluginErrors.length === 1 ? "" : "s"} failed to load (${pluginErrors.length})`,
        );
    }
    const backendError = takeBackendStartupError();
    if (backendError) {
        useToastStore.getState().show(backendError, 8000);
    }

    const shutdown = () => void exitApp();
    process.on("SIGINT", shutdown);
    process.on("SIGTERM", shutdown);
}

main().catch((err: unknown) => {
    console.error("[tui] Fatal:", err instanceof Error ? err.message : err);
    process.exit(1);
});
