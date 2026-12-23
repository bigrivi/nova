/** Slash command table (ported from DEFAULT_COMMAND_SPECS in nova/cli/commands.py) */
export type CommandSpec = {
    id: string;
    label: string;
    description: string;
    usage: string;
    aliases: string[];
};

export const COMMANDS: CommandSpec[] = [
    {
        id: "new",
        label: "New Session",
        description: "Start a new conversation in another tab",
        usage: "/new",
        aliases: ["n"],
    },
    {
        id: "close",
        label: "Close Tab",
        description: "Close the current session tab",
        usage: "/close",
        aliases: ["wc"],
    },
    {
        id: "reopen",
        label: "Reopen Tab",
        description: "Reopen the most recently closed session tab",
        usage: "/reopen",
        aliases: [],
    },
    {
        id: "tabs",
        label: "Tabs",
        description: "Show or hide the session tab strip",
        usage: "/tabs [on|off]",
        aliases: [],
    },
    {
        id: "sessions",
        label: "Sessions",
        description: "Browse and load sessions",
        usage: "/sessions",
        aliases: ["ls"],
    },
    {
        id: "rename",
        label: "Rename",
        description: "Rename the current session",
        usage: "/rename <name>",
        aliases: [],
    },
    {
        id: "clear",
        label: "Clear",
        description: "Clear the screen",
        usage: "/clear",
        aliases: [],
    },
    {
        id: "sidebar",
        label: "Sidebar",
        description: "Show or hide the session panel",
        usage: "/sidebar",
        aliases: [],
    },
    {
        id: "connect",
        label: "Connect Provider",
        description: "Connect a provider and discover its models",
        usage: "/connect",
        aliases: ["provider"],
    },
    {
        id: "models",
        label: "Models",
        description: "Show available models",
        usage: "/models",
        aliases: [],
    },
    {
        id: "variants",
        label: "Variants",
        description: "Browse and switch reasoning effort levels",
        usage: "/variants",
        aliases: [],
    },
    {
        id: "themes",
        label: "Themes",
        description: "Browse and switch UI themes",
        usage: "/themes",
        aliases: [],
    },
    {
        id: "permissions",
        label: "Permissions",
        description: "Show the permission mode and rules in force",
        usage: "/permissions",
        aliases: ["perms"],
    },
    {
        id: "rewind",
        label: "Rewind",
        description: "Undo a turn's file changes and drop the turns after it",
        usage: "/rewind",
        aliases: ["undo"],
    },
    {
        id: "edit",
        label: "Edit a Question",
        description: "Replace a question you asked earlier and answer it again",
        usage: "/edit",
        aliases: [],
    },
    {
        id: "stats",
        label: "Stats",
        description: "Tokens used and estimated cost, for this session or all of them",
        usage: "/stats",
        aliases: ["usage", "cost"],
    },
    {
        id: "tasks",
        label: "Tasks",
        description: "Show and cancel background tasks",
        usage: "/tasks",
        aliases: ["bg"],
    },
    {
        id: "review",
        label: "Review",
        description: "Ask the model to review the uncommitted diff",
        usage: "/review",
        aliases: [],
    },
    {
        id: "commit",
        label: "Commit",
        description: "Commit this session's changes after showing the message",
        usage: "/commit",
        aliases: [],
    },
    {
        id: "diff",
        label: "Diff",
        description: "Show what this session changed in git",
        usage: "/diff",
        aliases: ["changes"],
    },
    {
        id: "mcp",
        label: "MCP",
        description: "Show MCP servers and the tools they loaded",
        usage: "/mcp",
        aliases: [],
    },
    {
        id: "memory",
        label: "Memory",
        description: "Show and delete stored memories",
        usage: "/memory",
        aliases: ["memories"],
    },
    {
        id: "fork",
        label: "Fork",
        description: "Copy this conversation into a new session and switch to it",
        usage: "/fork",
        aliases: ["branch"],
    },
    {
        id: "regenerate",
        label: "Regenerate",
        description: "Answer the last question again, replacing the last answer",
        usage: "/regenerate",
        aliases: ["redo"],
    },
    {
        id: "compact",
        label: "Compact",
        description: "Summarise the history now to free context",
        usage: "/compact",
        aliases: [],
    },
    {
        id: "goal",
        label: "Goal",
        description: "Keep working toward an objective across turns",
        usage: "/goal <objective> | pause | resume | clear",
        aliases: [],
    },
    {
        id: "loop",
        label: "Loop",
        description: "Repeat a prompt in this session",
        usage: "/loop [interval] <prompt> [--times N] [--later] [--until <cond>] | status | pause | resume | stop",
        aliases: [],
    },
    {
        id: "help",
        label: "Help",
        description: "Show commands and keyboard shortcuts",
        usage: "/help",
        aliases: ["?"],
    },
    {
        id: "quit",
        label: "Quit",
        description: "Exit the application",
        usage: "/quit",
        aliases: ["q", "exit"],
    },
    {
        id: "agents",
        label: "Agents",
        description: "Browse and switch the active agent",
        usage: "/agents",
        aliases: [],
    },
    {
        id: "create-agent",
        label: "Create Agent",
        description: "Create a new agent",
        usage: "/create-agent",
        aliases: [],
    },
    {
        id: "delete-agent",
        label: "Delete Agent",
        description: "Delete an agent",
        usage: "/delete-agent",
        aliases: [],
    },
];

/** Resolve a command id or alias to the canonical id, or null when unknown. */
export function resolveCommandId(input: string): string | null {
    const id = input.trim().toLowerCase();
    if (!id) return null;
    const match = COMMANDS.find(
        (cmd) => cmd.id === id || cmd.aliases.includes(id),
    );
    return match?.id ?? null;
}

/** An unknown single-token `/word` command, or null. Paths with another slash
 *  (`/Users/me`) and bare `/` are not commands and are left to send as text. */
export function unknownSlashCommand(value: string): string | null {
    const trimmed = value.trim();
    if (!trimmed.startsWith("/")) return null;
    const first = trimmed.split(/\s+/)[0] ?? "";
    if (first.length <= 1 || first.slice(1).includes("/")) return null;
    const parsed = parseCommand(trimmed);
    if (!parsed) return null;
    return resolveCommandId(parsed.id) ? null : parsed.id;
}

/** Match commands by prefix (including aliases); an empty prefix returns no matches */
export function matchCommands(partial: string): CommandSpec[] {
    const text = partial.trim().toLowerCase();
    if (!text) return [];
    return COMMANDS.filter(
        (cmd) =>
            cmd.usage.toLowerCase().startsWith(text) ||
            cmd.aliases.some((a) => a.startsWith(text.replace(/^\//, ""))),
    );
}

/** Parse a full command input: /cmd args → { id, args }; returns null for non-commands */
export function parseCommand(
    input: string,
): { id: string; args: string } | null {
    if (!input.startsWith("/")) return null;
    const [raw, ...rest] = input.trim().slice(1).split(/\s+/);
    if (!raw) return null;
    return { id: raw.toLowerCase(), args: rest.join(" ") };
}
