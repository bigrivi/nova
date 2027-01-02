/** Shared heading and loading/error states for generic plugin panels. */
import type { ReactNode } from "react";

import { useTheme } from "../context/theme.tsx";
import { PanelHeading } from "./sidebar/PanelHeading.tsx";

export function PluginPanelShell({
    title,
    loading,
    error,
    children,
}: {
    title: string;
    loading: boolean;
    error: string | null;
    children: ReactNode;
}) {
    const theme = useTheme();
    return (
        <box flexDirection="column" flexShrink={0} width="100%">
            <PanelHeading label={title} />
            {loading ? (
                <text fg={theme.text.muted} content="Loading…" wrapMode="none" />
            ) : error !== null ? (
                <box flexDirection="column">
                    <text
                        fg={theme.feedback.error}
                        content={`Failed to load: ${error}`}
                        wrapMode="none"
                        truncate
                    />
                    <text
                        fg={theme.text.muted}
                        content="Retry by reopening this panel."
                        wrapMode="none"
                    />
                </box>
            ) : (
                children
            )}
        </box>
    );
}
