/** /help screen: every command with its description, plus keyboard shortcuts. */
import { COMMANDS } from "../../commands.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { ScrollText } from "./ScrollText.tsx";

/** Keys the shell listens for, including ones the status bar has no room for. */
export const KEY_SHORTCUTS: readonly [string, string][] = [
    ["Enter", "send a message (steers while a turn is running)"],
    ["Shift+Enter", "new line in the composer"],
    ["Esc", "interrupt the running turn / close panel or screen"],
    ["Shift+Tab", "cycle permission mode"],
    ["Up / Down", "recall earlier prompts (empty composer: Down opens subagents)"],
    ["Ctrl+O", "expand or collapse tool output, groups, and reasoning"],
    ["Ctrl+B", "toggle the session sidebar (full-screen on narrow terminals)"],
    ["Ctrl+T / Ctrl+W", "new chat tab / close the current tab"],
    ["Ctrl+Tab or Alt+Up/Down", "switch between chat tabs"],
    ["Ctrl+1..9", "jump to a chat tab"],
    ["Ctrl+C", "exit Nova TUI"],
    ["@", "complete a workspace path or subagent mention"],
];

/** Title, subtitle and body lines for the help screen. */
export function helpLines(): string[] {
    const commands = COMMANDS.map(
        (cmd) => `  ${cmd.usage.padEnd(28)} ${cmd.description}`,
    );
    const keys = KEY_SHORTCUTS.map(
        ([key, description]) => `  ${key.padEnd(28)} ${description}`,
    );
    return [
        "Commands",
        ...commands,
        "",
        "Keyboard",
        ...keys,
        "",
        "Press esc or q to close.",
    ];
}

export function HelpScreen() {
    return (
        <ScrollText
            title="Help"
            subtitle="/ commands · esc close"
            lines={helpLines()}
            onClose={() => useScreenStore.getState().close()}
        />
    );
}
