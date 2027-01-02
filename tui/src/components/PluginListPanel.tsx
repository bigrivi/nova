/** Generic "list" plugin panel: one row per item from the plugin proxy. */
import { useState } from "react";

import { useTheme } from "../context/theme.tsx";
import type {
    PluginContributionAction,
    PluginContributionData,
} from "../lib/contributions.ts";
import { logWarn } from "../lib/errors.ts";
import {
    executePluginAction,
    usePluginContributionData,
} from "../lib/plugin-data.ts";
import { PluginPanelShell } from "./PluginPanelShell.tsx";

export type PluginPanelProps = {
    plugin: string;
    title: string;
    data?: PluginContributionData;
    actions?: PluginContributionAction[];
    sessionId: string | null;
};

function itemText(item: Record<string, unknown>, ...keys: string[]): string {
    for (const key of keys) {
        const value = item[key];
        if (typeof value === "string" && value) return value;
        if (typeof value === "number" || typeof value === "boolean") {
            return String(value);
        }
    }
    return "";
}

export function parseListItems(payload: unknown): Record<string, unknown>[] {
    const raw = Array.isArray(payload)
        ? payload
        : payload !== null && typeof payload === "object"
          ? ((payload as Record<string, unknown>).items ??
            (payload as Record<string, unknown>).data)
          : undefined;
    if (!Array.isArray(raw)) return [];
    return raw.filter(
        (entry): entry is Record<string, unknown> =>
            entry !== null && typeof entry === "object" && !Array.isArray(entry),
    );
}

export function PluginListPanel({
    plugin,
    title,
    data,
    actions,
    sessionId,
}: PluginPanelProps) {
    const theme = useTheme();
    const { payload, loading, error, refetch } = usePluginContributionData(
        plugin,
        data,
        sessionId,
    );
    const [busy, setBusy] = useState<string | null>(null);
    const items = parseListItems(payload);

    const runAction = (action: PluginContributionAction, itemIndex: number) => {
        const item = items[itemIndex] ?? {};
        const key = `${action.id}:${itemIndex}`;
        if (busy !== null) return;
        setBusy(key);
        void executePluginAction(plugin, action, item, sessionId)
            .then(() => refetch())
            .catch((err: unknown) => {
                logWarn("plugin panel action failed", err);
            })
            .finally(() => setBusy(null));
    };

    return (
        <PluginPanelShell title={title} loading={loading} error={error}>
            {items.length === 0 ? (
                <text fg={theme.text.muted} content="No items." wrapMode="none" />
            ) : (
                <box flexDirection="column">
                    {items.map((item, index) => {
                        const heading =
                            itemText(item, "title", "label", "name", "id") ||
                            "Untitled";
                        const subtitle = itemText(item, "subtitle", "description");
                        const status = itemText(item, "status", "state");
                        return (
                            <box key={index} flexDirection="column">
                                <box flexDirection="row" gap={1}>
                                    <text
                                        flexGrow={1}
                                        fg={theme.text.base}
                                        content={heading}
                                        wrapMode="none"
                                        truncate
                                    />
                                    {status ? (
                                        <text
                                            flexShrink={0}
                                            fg={theme.text.muted}
                                            content={status}
                                            wrapMode="none"
                                        />
                                    ) : null}
                                </box>
                                {subtitle ? (
                                    <text
                                        fg={theme.text.muted}
                                        content={subtitle}
                                        wrapMode="none"
                                        truncate
                                    />
                                ) : null}
                                {actions?.map((action) => (
                                    <box
                                        key={action.id}
                                        onMouseUp={() => runAction(action, index)}
                                    >
                                        <text
                                            fg={theme.markdown.link}
                                            content={`[${action.label}]`}
                                            wrapMode="none"
                                        />
                                    </box>
                                ))}
                            </box>
                        );
                    })}
                </box>
            )}
        </PluginPanelShell>
    );
}
