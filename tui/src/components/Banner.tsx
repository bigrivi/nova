/** Welcome banner — mirrors nova/cli/chat_app.py::_print_banner */
import { memo } from "react";
import { useApp } from "../context/app.tsx";
import { useTheme } from "../context/theme.tsx";
import { modelLabel, providerLabel } from "../lib/catalog.ts";
import { shortenPath } from "../lib/status-format.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { WORKSPACE_DIR } from "../workspace.ts";

/** The one-line hint replacing the old dump of every command usage. */
export function bannerText(): string {
    return "/ for commands · /help for keys · @ to mention files";
}

export const Banner = memo(function Banner() {
    const theme = useTheme();
    const provider = useChatStore((s) => s.provider);
    const model = useChatStore((s) => s.model);
    const catalog = useApp().catalog;
    const modelName = modelLabel(catalog, provider, model);
    const providerName = providerLabel(catalog, provider);
    const home = process.env.HOME || "";
    const cwd = shortenPath(WORKSPACE_DIR, home, 60);

    return (
        <box
            flexDirection="column"
            border
            borderStyle="rounded"
            borderColor={theme.border.base}
            paddingX={2}
            paddingY={1}
        >
            <text fg={theme.primary.muted} content={`Nova TUI  v${process.env.NOVA_VERSION ?? "dev"}`} />
            <box flexDirection="row" marginTop={1}>
                <box width={14} flexShrink={0}>
                    <text fg={theme.text.muted} content="Model" />
                </box>
                <text fg={theme.text.base} content={modelName || model || "—"} />
            </box>
            <box flexDirection="row">
                <box width={14} flexShrink={0}>
                    <text fg={theme.text.muted} content="Provider" />
                </box>
                <text fg={theme.text.base} content={providerName || provider || "—"} />
            </box>
            <box flexDirection="row">
                <box width={14} flexShrink={0}>
                    <text fg={theme.text.muted} content="Workspace" />
                </box>
                <text fg={theme.text.base} content={cwd} />
            </box>
            <box marginTop={1}>
                <text fg={theme.text.muted} content={bannerText()} />
            </box>
        </box>
    );
});
