/** Generic "key-value" plugin panel: one row per entry. */
import { useTheme } from "../context/theme.tsx";
import { usePluginContributionData } from "../lib/plugin-data.ts";
import { PluginPanelShell } from "./PluginPanelShell.tsx";
import type { PluginPanelProps } from "./PluginListPanel.tsx";

export type KeyValueEntry = { key: string; value: string };

function valueText(value: unknown): string {
    if (value === null || value === undefined) return "";
    if (typeof value === "string") return value;
    if (typeof value === "number" || typeof value === "boolean") {
        return String(value);
    }
    return JSON.stringify(value);
}

export function parseKeyValueEntries(payload: unknown): KeyValueEntry[] {
    if (payload === null || typeof payload !== "object") return [];
    const record = payload as Record<string, unknown>;
    const raw = Array.isArray(payload)
        ? payload
        : (record.entries ?? record.items ?? record.data);
    if (Array.isArray(raw)) {
        const entries: KeyValueEntry[] = [];
        for (const entry of raw) {
            if (entry === null || typeof entry !== "object" || Array.isArray(entry)) {
                continue;
            }
            const item = entry as Record<string, unknown>;
            const key = item.key ?? item.label ?? item.name;
            if (typeof key !== "string") continue;
            entries.push({ key, value: valueText(item.value) });
        }
        return entries;
    }
    if (Array.isArray(payload)) return [];
    return Object.entries(record)
        .filter(([key]) => key !== "items" && key !== "entries" && key !== "data")
        .map(([key, value]) => ({ key, value: valueText(value) }));
}

export function PluginKeyValuePanel({
    plugin,
    title,
    data,
    sessionId,
}: PluginPanelProps) {
    const theme = useTheme();
    const { payload, loading, error } = usePluginContributionData(
        plugin,
        data,
        sessionId,
    );
    const entries = parseKeyValueEntries(payload);
    return (
        <PluginPanelShell title={title} loading={loading} error={error}>
            {entries.length === 0 ? (
                <text fg={theme.text.muted} content="No entries." wrapMode="none" />
            ) : (
                <box flexDirection="column">
                    {entries.map((entry) => (
                        <box key={entry.key} flexDirection="row" gap={1}>
                            <text
                                flexShrink={0}
                                fg={theme.text.muted}
                                content={entry.key}
                                wrapMode="none"
                            />
                            <text
                                flexGrow={1}
                                fg={theme.text.base}
                                content={entry.value}
                                wrapMode="none"
                                truncate
                            />
                        </box>
                    ))}
                </box>
            )}
        </PluginPanelShell>
    );
}
