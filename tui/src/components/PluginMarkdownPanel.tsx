/** Generic "markdown" plugin panel: fetched text through MarkdownPart.
 *
 *  The OpenTUI markdown renderer passes raw HTML through as markup text, so
 *  angle brackets are escaped first; no raw HTML reaches the terminal.
 */
import { useTheme } from "../context/theme.tsx";
import { usePluginContributionData } from "../lib/plugin-data.ts";
import { MarkdownPart } from "./parts/MarkdownPart.tsx";
import { PluginPanelShell } from "./PluginPanelShell.tsx";
import type { PluginPanelProps } from "./PluginListPanel.tsx";

export function escapeHtmlAngles(text: string): string {
    return text.replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export function parseMarkdownText(payload: unknown): string {
    if (typeof payload === "string") return payload;
    if (payload === null || typeof payload !== "object") return "";
    const record = payload as Record<string, unknown>;
    for (const key of ["text", "markdown", "content"]) {
        if (typeof record[key] === "string") return record[key];
    }
    return "";
}

export function PluginMarkdownPanel({
    plugin,
    title,
    data,
    sessionId,
    text,
}: PluginPanelProps & { text?: string }) {
    const theme = useTheme();
    const { payload, loading, error } = usePluginContributionData(
        plugin,
        data,
        sessionId,
    );
    const rendered = parseMarkdownText(payload) || text || "";
    return (
        <PluginPanelShell title={title} loading={loading} error={error}>
            {rendered ? (
                <MarkdownPart text={escapeHtmlAngles(rendered)} streaming={false} />
            ) : (
                <text fg={theme.text.muted} content="No content." wrapMode="none" />
            )}
        </PluginPanelShell>
    );
}
