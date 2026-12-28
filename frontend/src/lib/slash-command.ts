import type {
    NovaSlashCommands,
    NovaSlashCommand,
    NovaSlashSkill,
} from "../types/nova";

/** A slash token under the caret at the start of the composer text. */
export type SlashMention = {
    query: string;
    start: number;
    end: number;
};

import { builtinSlashEntries, isBuiltinSlashName } from "./builtin-slash";

/** One row in the slash menu: a built-in, a custom command, or a skill. */
export type SlashEntry = {
    kind: "builtin" | "command" | "skill";
    /** Text inserted after `/` when picked (`skill:<id>` when shadowed). */
    token: string;
    /** Display label: command name, or skill display name. */
    name: string;
    /** Lookup key: command name, or skill id. */
    key: string;
    description: string;
    body: string;
    scope: string;
};

/**
 * Split a raw argument string on whitespace, honouring single and double
 * quotes (which are removed). An unterminated quote is tolerated: the rest of
 * the string belongs to that argument.
 */
export function splitCommandArgs(raw: string): string[] {
    const args: string[] = [];
    let current = "";
    let hasToken = false;
    let quote: string | null = null;
    for (const ch of raw) {
        if (quote) {
            if (ch === quote) {
                quote = null;
            } else {
                current += ch;
            }
            continue;
        }
        if (ch === '"' || ch === "'") {
            quote = ch;
            hasToken = true;
        } else if (/\s/.test(ch)) {
            if (hasToken) {
                args.push(current);
                current = "";
                hasToken = false;
            }
        } else {
            current += ch;
            hasToken = true;
        }
    }
    if (hasToken) args.push(current);
    return args;
}

function expandBraced(
    match: string,
    inner: string,
    raw: string,
    args: string[],
): string {
    if (inner === "ARGUMENTS" || inner === "@") return raw;

    const atDefault = /^@:-([\s\S]*)$/.exec(inner);
    if (atDefault) return args.length === 0 ? (atDefault[1] ?? "") : raw;

    const atSlice = /^@:(\d+)(?::(\d+))?$/.exec(inner);
    if (atSlice) {
        const start = Math.max(1, Number(atSlice[1]));
        if (start > args.length) return "";
        const slice =
            atSlice[2] === undefined
                ? args.slice(start - 1)
                : args.slice(start - 1, start - 1 + Number(atSlice[2]));
        return slice.join(" ");
    }

    const positionalDefault = /^(\d+):-([\s\S]*)$/.exec(inner);
    if (positionalDefault) {
        const value = args[Number(positionalDefault[1]) - 1];
        return value ? value : (positionalDefault[2] ?? "");
    }

    if (/^\d+$/.test(inner)) return args[Number(inner) - 1] ?? "";

    return match;
}

/**
 * Expand argument placeholders in a command body in a single pass (expanded
 * text is never rescanned): `$ARGUMENTS`/`$@`/`${@}` take the raw argument
 * string, `$1..$N`/`${N}` take positional arguments (multi-digit first),
 * `${N:-default}` falls back when an argument is missing or empty,
 * `${@:-default}` when there are no arguments, and `${@:N[:L]}` slices the
 * positional list. Unknown `${...}` forms are left untouched.
 */
export function expandCustomCommand(body: string, rawArgs: string): string {
    const raw = rawArgs.trim();
    const args = splitCommandArgs(rawArgs);
    return body.replace(
        /\$\{([^}]*)\}|\$ARGUMENTS\b|\$@|\$(\d+)/g,
        (
            match: string,
            braced: string | undefined,
            digits: string | undefined,
        ) => {
            if (braced !== undefined) {
                return expandBraced(match, braced, raw, args);
            }
            if (digits !== undefined) {
                return args[Number(digits) - 1] ?? "";
            }
            return raw;
        },
    );
}

/**
 * Expand a skill body; when nothing was substituted and raw arguments remain,
 * append them as an `Arguments:` section (mirrors the TUI dispatch rule).
 */
export function expandSkillBody(body: string, rawArgs: string): string {
    const expanded = expandCustomCommand(body, rawArgs);
    return expanded === body && rawArgs.trim()
        ? `${expanded}\n\nArguments: ${rawArgs.trim()}`
        : expanded;
}

/**
 * The slash token the caret currently sits in, or null. The text must start
 * (after leading whitespace) with `/`, the caret must sit before the first
 * whitespace, and the first token must not contain a second `/` (so a path
 * such as `/usr/bin` does not open the menu).
 */
export function detectSlash(value: string, caret: number): SlashMention | null {
    const start = value.length - value.trimStart().length;
    if (value[start] !== "/") {
        return null;
    }
    const spaceAt = value.slice(start).search(/\s/);
    const firstSpace = spaceAt === -1 ? -1 : start + spaceAt;
    if (firstSpace !== -1 && caret > firstSpace) {
        return null;
    }
    const tokenEnd = firstSpace === -1 ? value.length : firstSpace;
    if (value.slice(start + 1, tokenEnd).includes("/")) {
        return null;
    }
    if (caret < start + 1) {
        return null;
    }
    return { query: value.slice(start + 1, caret), start, end: caret };
}

function commandEntry(command: NovaSlashCommand): SlashEntry {
    return {
        kind: "command",
        token: command.name,
        name: command.name,
        key: command.name,
        description: command.description,
        body: command.body,
        scope: command.scope,
    };
}

function skillEntry(skill: NovaSlashSkill, shadowed: boolean): SlashEntry {
    return {
        kind: "skill",
        token: shadowed ? `skill:${skill.id}` : skill.id,
        name: skill.name,
        key: skill.id,
        description: skill.description,
        body: skill.body,
        scope: skill.scope,
    };
}

/** Every menu row in priority order: built-ins first, then custom commands,
 * then skills. A custom command colliding with a built-in is dropped (the
 * built-in wins); a skill colliding with a command or built-in is entered
 * as `/skill:<id>`. */
export function slashEntries(catalog: NovaSlashCommands): SlashEntry[] {
    const commandNames = new Set(
        catalog.commands.map((command) => command.name.toLowerCase()),
    );
    return [
        ...builtinSlashEntries(),
        ...catalog.commands
            .filter((command) => !isBuiltinSlashName(command.name))
            .map(commandEntry),
        ...catalog.skills.map((skill) =>
            skillEntry(
                skill,
                commandNames.has(skill.id.toLowerCase()) ||
                    isBuiltinSlashName(skill.id),
            ),
        ),
    ];
}

/**
 * Entries matching `query` (case-insensitive substring on token, key, name or
 * description); blank query keeps all. A `skill:` prefix restricts to skills.
 */
export function filterSlashCommands(
    catalog: NovaSlashCommands,
    query: string,
): SlashEntry[] {
    let needle = query.trim().toLowerCase();
    let skillsOnly = false;
    if (needle.startsWith("skill:")) {
        skillsOnly = true;
        needle = needle.slice("skill:".length).trim();
    }
    const entries = slashEntries(catalog).filter(
        (entry) => !skillsOnly || entry.kind === "skill",
    );
    if (!needle) {
        return entries;
    }
    return entries.filter((entry) =>
        [entry.token, entry.key, entry.name, entry.description].some((field) =>
            field.toLowerCase().includes(needle),
        ),
    );
}

/** Replace the slash token up to the caret with `/<token>` plus a trailing
 * space (keeping an existing separator instead of doubling it). */
export function applySlashCommand(
    text: string,
    slash: SlashMention,
    entry: SlashEntry,
): { text: string; caret: number } {
    const token = /^\s/.test(text.slice(slash.end))
        ? `/${entry.token}`
        : `/${entry.token} `;
    return {
        text: `${text.slice(0, slash.start)}${token}${text.slice(slash.end)}`,
        caret: slash.start + token.length,
    };
}

function findCommand(
    catalog: NovaSlashCommands,
    name: string,
): NovaSlashCommand | undefined {
    return catalog.commands.find(
        (command) => command.name.toLowerCase() === name,
    );
}

function findSkill(
    catalog: NovaSlashCommands,
    id: string,
): NovaSlashSkill | undefined {
    return catalog.skills.find((skill) => skill.id.toLowerCase() === id);
}

/**
 * Expand a submitted `/cmd args` prompt against the catalog: custom commands
 * win over skills, and a `skill:` prefix forces the skill. Unknown names
 * return the prompt unchanged.
 */
export function expandSlashPrompt(
    prompt: string,
    catalog: NovaSlashCommands,
): string {
    const trimmed = prompt.trim();
    if (!trimmed.startsWith("/")) {
        return prompt;
    }
    const space = trimmed.search(/\s/);
    const token = (space === -1 ? trimmed : trimmed.slice(0, space))
        .slice(1)
        .toLowerCase();
    const rawArgs = space === -1 ? "" : trimmed.slice(space + 1);
    if (!token) {
        return prompt;
    }
    if (token.startsWith("skill:")) {
        const skill = findSkill(catalog, token.slice("skill:".length));
        return skill ? expandSkillBody(skill.body, rawArgs) : prompt;
    }
    const command = findCommand(catalog, token);
    if (command) {
        return expandCustomCommand(command.body, rawArgs);
    }
    const skill = findSkill(catalog, token);
    return skill ? expandSkillBody(skill.body, rawArgs) : prompt;
}
