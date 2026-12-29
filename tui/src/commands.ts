import {
    describeCustomCommand,
    findCustomCommand,
    loadCustomCommands,
} from "./lib/custom-commands.ts";
import { findMenuSkill, loadMenuSkills } from "./lib/skill-commands.ts";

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
        id: "export",
        label: "Export",
        description: "Export this session to a markdown or JSONL file",
        usage: "/export [md|jsonl] [path]",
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
        id: "pr-comments",
        label: "PR comments",
        description: "Show review and discussion comments on this branch's pull request",
        usage: "/pr-comments",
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
        id: "init",
        label: "Initialize Project Instructions",
        description: "Create a starter AGENTS.md in the workspace root",
        usage: "/init",
        aliases: [],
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
        id: "context",
        label: "Context",
        description: "Show context usage and its breakdown",
        usage: "/context",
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
        id: "worktree",
        label: "Worktree",
        description: "List git worktrees, or remove one (create via nova -w)",
        usage: "/worktree [list] | create <name> | remove <name>",
        aliases: ["wt"],
    },
    {
        id: "loop",
        label: "Loop",
        description: "Repeat a prompt in this session",
        usage: "/loop [interval] [prompt] [--times N] [--later] [--until <cond>] [--until-cmd <cmd>] | status | pause | resume | stop",
        aliases: [],
    },
    {
        id: "btw",
        label: "By The Way",
        description:
            "Ask a side question about this conversation, off the record",
        usage: "/btw <question>",
        aliases: [],
    },
    {
        id: "statusline",
        label: "Statusline",
        description: "Configure the status bar",
        usage: "/statusline [on|off|reset|list]",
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
    if (match) return match.id;
    const custom = findCustomCommand(id);
    if (custom) return custom.name;
    const skill = findMenuSkill(id);
    return skill ? `skill:${skill.id}` : null;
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
    const builtin = COMMANDS.filter(
        (cmd) =>
            cmd.usage.toLowerCase().startsWith(text) ||
            cmd.aliases.some((a) => a.startsWith(text.replace(/^\//, ""))),
    );
    // Custom commands trail the builtins; a name a builtin already answers
    // (id or alias) or an id already shown never gets a second row.
    const taken = new Set<string>(builtin.map((cmd) => cmd.id));
    const builtinNames = new Set(
        COMMANDS.flatMap((cmd) => [cmd.id, ...cmd.aliases]),
    );
    const customCommands = loadCustomCommands();
    const customNames = new Set(customCommands.map((cmd) => cmd.name));
    const custom = customCommands
        .filter(
            (cmd) =>
                !builtinNames.has(cmd.name) &&
                !taken.has(cmd.name) &&
                `/${cmd.name}`.startsWith(text),
        )
        .map((cmd) => ({
            id: cmd.name,
            label: cmd.name,
            description:
                cmd.description ||
                describeCustomCommand(cmd.body) ||
                "(custom command)",
            usage: `/${cmd.name}`,
            aliases: [] as string[],
        }));
    // Skills trail custom commands. A skill shadowed by a builtin or custom
    // command is only reachable through the forced `/skill:<id>` form.
    const skills = loadMenuSkills()
        .filter((skill) => {
            const usage = `/${skill.id}`;
            const forced = `/skill:${skill.id}`;
            return usage.startsWith(text) || forced.startsWith(text);
        })
        .map((skill) => {
            const shadowed =
                builtinNames.has(skill.id) || customNames.has(skill.id);
            return {
                id: shadowed ? `skill:${skill.id}` : skill.id,
                label: skill.name,
                description: `${skill.description || "(skill)"} ${
                    shadowed ? "[skill · shadowed]" : "[skill]"
                }`,
                usage: shadowed ? `/skill:${skill.id}` : `/${skill.id}`,
                aliases: [] as string[],
            };
        });
    return [...builtin, ...custom, ...skills];
}

/** Parse a full command input: /cmd args → { id, args }; returns null for non-commands */
export function parseCommand(
    input: string,
): { id: string; args: string; rawArgs: string } | null {
    if (!input.startsWith("/")) return null;
    const body = input.trim().slice(1);
    const [raw, ...rest] = body.split(/\s+/);
    if (!raw) return null;
    const firstSpace = body.search(/\s/);
    return {
        id: raw.toLowerCase(),
        args: rest.join(" "),
        rawArgs: firstSpace >= 0 ? body.slice(firstSpace).trim() : "",
    };
}
