/** Launch screen decoration: the block-letter mark shown above the composer. */
import { memo, type ReactNode } from "react";
import { useTheme } from "../../context/theme.tsx";
import { getSlot } from "../../plugins/registry.ts";
import { NovaLogo } from "./NovaLogo.tsx";

export const LaunchScreen = memo(function LaunchScreen() {
    const theme = useTheme();
    const slot = getSlot("home_logo");
    let content: ReactNode = <NovaLogo />;
    if (slot) {
        try {
            content = slot({ theme });
        } catch (error: unknown) {
            console.error(
                `[tui plugin] home_logo slot failed: ${error instanceof Error ? error.message : String(error)}`,
            );
        }
    }
    return (
        <box alignItems="center" marginBottom={2}>
            {content}
        </box>
    );
});
