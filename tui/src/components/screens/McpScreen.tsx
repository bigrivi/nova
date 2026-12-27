/** MCP panel: which servers loaded, which tools they gave the agent, what failed */
import { useKeyboard } from "@opentui/react";
import { useCallback, useEffect, useState } from "react";
import {
    clearMcpAuth,
    deleteMcpServer,
    getMcpAuthStatus,
    listMcpServers,
    startMcpAuth,
} from "../../api/mcp.ts";
import type { NovaMcpAuthStatus, NovaMcpServer } from "../../api/types.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { useTheme } from "../../context/theme.tsx";
import {
    mcpAuthAction,
    mcpAuthScopeLine,
    mcpLine,
    mcpToolSummary,
    mcpTransportLine,
} from "../../lib/mcp-format.ts";
import { openExternalUrl } from "../../lib/open-url.ts";
import { ScreenLoading } from "./ScreenLoading.tsx";
import { ScreenPanel } from "./ScreenPanel.tsx";
import { SearchableList } from "./SearchableList.tsx";
import { useListScreen } from "./use-list-screen.ts";

export function McpScreen({
    openUrl = openExternalUrl,
}: { openUrl?: (url: string) => boolean } = {}) {
    const [selected, setSelected] = useState<NovaMcpServer | null>(null);
    const [confirming, setConfirming] = useState(false);
    const [authStatuses, setAuthStatuses] = useState<
        Record<string, NovaMcpAuthStatus>
    >({});
    const { items, ready, error, reload } = useListScreen(listMcpServers);

    const refreshAuth = useCallback(() => {
        // A failed status read must not blank the server list: auth simply
        // falls back to "none" until a later refresh succeeds.
        getMcpAuthStatus()
            .then(setAuthStatuses)
            .catch(() => setAuthStatuses({}));
    }, []);

    useEffect(() => {
        refreshAuth();
    }, [refreshAuth]);

    useKeyboard((key) => {
        if (!selected) return;
        if (key.name === "escape" || key.name === "q") {
            if (confirming) {
                setConfirming(false);
            } else {
                setSelected(null);
            }
            return;
        }
        if (confirming) {
            if (key.name === "y") void remove(selected);
            return;
        }
        if (key.name === "d") {
            setConfirming(true);
            return;
        }
        if (key.name === "a") {
            void runAuth(selected);
        }
    });

    async function runAuth(server: NovaMcpServer): Promise<void> {
        const action = mcpAuthAction(server, authStatuses[server.name]);
        const toast = useToastStore.getState().show;
        if (action === "none") {
            toast("OAuth only applies to http servers", 3000);
            return;
        }
        try {
            if (action === "clear") {
                await clearMcpAuth(server.name);
                toast(`Cleared authorization for ${server.name}`, 3000);
                refreshAuth();
                reload();
                return;
            }
            const url = await startMcpAuth(server.name);
            if (openUrl(url)) {
                toast(
                    "Complete authorization in the browser, then reopen this screen",
                    5000,
                );
            } else {
                toast(`Open this URL to authorize: ${url}`, 10000);
            }
        } catch (err) {
            toast(
                `Authorization failed: ${err instanceof Error ? err.message : String(err)}`,
                4000,
            );
        }
    }

    async function remove(server: NovaMcpServer): Promise<void> {
        setConfirming(false);
        try {
            await deleteMcpServer(server.name);
            setSelected(null);
            reload();
            useToastStore.getState().show(`Removed ${server.name}`, 3000);
        } catch (err) {
            useToastStore
                .getState()
                .show(
                    `Delete failed: ${err instanceof Error ? err.message : String(err)}`,
                    4000,
                );
        }
    }

    if (!ready) {
        return <ScreenLoading message={error || "Loading MCP servers..."} />;
    }

    if (selected) {
        return (
            <McpDetail
                server={selected}
                confirming={confirming}
                authStatus={authStatuses[selected.name]}
            />
        );
    }

    return (
        <SearchableList
            title="MCP servers"
            items={items.map((server) => ({
                label: mcpLine(server, authStatuses[server.name]),
                value: server.name,
            }))}
            onSelect={(value) => {
                const server = items.find((entry) => entry.name === value);
                if (server) setSelected(server);
            }}
            onClose={() => useScreenStore.getState().close()}
            emptyText={error || "no MCP servers configured"}
        />
    );
}

function McpDetail({
    server,
    confirming,
    authStatus,
}: {
    server: NovaMcpServer;
    confirming: boolean;
    authStatus: NovaMcpAuthStatus | undefined;
}) {
    const theme = useTheme();
    const loaded = server.loaded_tools ?? [];
    const skipped = server.skipped_tools ?? [];
    const authScopeLine = mcpAuthScopeLine(server, authStatus);
    const authAction = mcpAuthAction(server, authStatus);

    return (
        <ScreenPanel width="75%">
            <box flexDirection="column" gap={1}>
                <text fg={theme.text.base} content={server.name} />
                <text fg={theme.text.muted} content={mcpTransportLine(server)} />
                <text fg={theme.text.muted} content={mcpToolSummary(server)} />
                {authScopeLine ? (
                    <text fg={theme.text.faint} content={authScopeLine} />
                ) : null}
                {server.env_keys.length > 0 ? (
                    <text
                        fg={theme.text.faint}
                        content={`env: ${server.env_keys.join(", ")}`}
                    />
                ) : null}
                {server.header_keys.length > 0 ? (
                    <text
                        fg={theme.text.faint}
                        content={`headers: ${server.header_keys.join(", ")}`}
                    />
                ) : null}
                {server.error ? (
                    <text fg={theme.feedback.error} content={server.error} />
                ) : null}
                <box flexDirection="column">
                    {loaded.map((tool) => (
                        <text
                            key={tool}
                            fg={theme.text.muted}
                            content={`  ${tool}`}
                        />
                    ))}
                    {skipped.map((entry) => (
                        <text
                            key={`skip-${entry.tool}`}
                            fg={theme.feedback.error}
                            content={`  ${entry.tool} — ${entry.reason}`}
                        />
                    ))}
                </box>
                <text
                    fg={confirming ? theme.feedback.error : theme.text.faint}
                    content={
                        confirming
                            ? `remove ${server.name}? y confirm · esc cancel`
                            : authAction === "none"
                              ? "d remove · esc back"
                              : authAction === "clear"
                                ? "a clear auth · d remove · esc back"
                                : "a auth · d remove · esc back"
                    }
                />
            </box>
        </ScreenPanel>
    );
}
