/** Custom slash commands: Markdown files under `.nova/commands/`.

 * Project commands (`<workspace>/.nova/commands/`) win over user commands
 * (`~/.nova/commands/`); builtin commands win over both (enforced in
 * `commands.ts`). Loaded synchronously and cached module-wide: refresh with
 * `refreshCustomCommands()` after files change. */
import {
    readdirSync,
    readFileSync,
    type Dirent,
} from "node:fs";
import { basename, join, relative } from "node:path";
import { novaHome } from "../api/port.ts";
import { WORKSPACE_DIR } from "../workspace.ts";

export type CustomCommand = {
    name: string;
    description: string;
    body: string;
    scope: "project" | "user";
    dir: string;
};

const MAX_BODY_BYTES = 25000;

let cache: { key: string; commands: CustomCommand[] } | null = null;

/** Drop the loaded-commands cache; the next load re-reads both directories. */
export function refreshCustomCommands(): void {
    cache = null;
}

function commandsDir(
    root: string,
    scope: "project" | "user",
): string {
    // A caller may pass either the home directory itself or a Nova home
    // (`~/.nova`); accept both so tests can point at either shape.
    if (scope === "user" && basename(root) === ".nova") {
        return join(root, "commands");
    }
    return join(root, ".nova", "commands");
}

function userCommandsDir(opts?: { homeDir?: string }): string {
    if (opts?.homeDir) return commandsDir(opts.homeDir, "user");
    return join(novaHome(), "commands");
}

/** Recursively list `.md` files under *dir*, skipping dotfiles and dotdirs,
 *  sorted by relative path so same-name collisions resolve deterministically. */
function listMarkdownFiles(dir: string): string[] {
    const found: string[] = [];

    function walk(current: string): void {
        let entries: Dirent[];
        try {
            entries = readdirSync(current, { withFileTypes: true });
        } catch {
            return;
        }
        for (const entry of entries) {
            if (entry.name.startsWith(".")) continue;
            const path = join(current, entry.name);
            if (entry.isDirectory()) {
                walk(path);
            } else if (entry.name.toLowerCase().endsWith(".md")) {
                found.push(path);
            }
        }
    }

    walk(dir);
    return found.sort((a, b) =>
        relative(dir, a).localeCompare(relative(dir, b)),
    );
}

function loadFromDir(
    dir: string,
    scope: "project" | "user",
    seen: Set<string>,
): CustomCommand[] {
    const commands: CustomCommand[] = [];
    for (const path of listMarkdownFiles(dir)) {
        const name = basename(path)
            .replace(/\.md$/i, "")
            .toLowerCase();
        if (!name || seen.has(name)) continue;
        let body: string;
        try {
            const buf = readFileSync(path);
            body = buf.subarray(0, MAX_BODY_BYTES).toString("utf-8");
        } catch {
            // One unreadable file must not take the rest down with it.
            continue;
        }
        seen.add(name);
        commands.push({
            name,
            description: describeCustomCommand(body),
            body,
            scope,
            dir,
        });
    }
    return commands;
}

/**
 * Load custom commands from the project and user command directories.
 *
 * Project commands win over user commands of the same name; within one
 * directory the first file by relative path wins. Results are cached by the
 * directory pair; call `refreshCustomCommands()` to reload. Missing
 * directories yield an empty list for that scope.
 *
 * Args:
 *     opts: Optional roots. `workspaceDir` defaults to the resolved workspace
 *         and `homeDir` to the home directory (a `.nova` directory is also
 *         accepted, matching `novaHome()`).
 *
 * Returns:
 *     Project commands followed by user commands, de-duplicated by name.
 */
export function loadCustomCommands(opts?: {
    workspaceDir?: string;
    homeDir?: string;
}): CustomCommand[] {
    const projectDir = commandsDir(
        opts?.workspaceDir ?? WORKSPACE_DIR,
        "project",
    );
    const userDir = userCommandsDir(opts);
    const key = `${projectDir}\0${userDir}`;
    if (cache?.key === key) return cache.commands;
    const seen = new Set<string>();
    const commands = [
        ...loadFromDir(projectDir, "project", seen),
        ...loadFromDir(userDir, "user", seen),
    ];
    cache = { key, commands };
    return commands;
}

/** Find a loaded custom command by (case-insensitive) name. */
export function findCustomCommand(
    name: string,
): CustomCommand | undefined {
    const wanted = name.trim().replace(/^\//, "").toLowerCase();
    if (!wanted) return undefined;
    return loadCustomCommands().find((cmd) => cmd.name === wanted);
}

/**
 * One-line summary of a command body: skip leading YAML frontmatter, take the
 * first non-empty line, strip leading `#`/`*`/backtick markers, collapse
 * whitespace, and truncate to 80 characters.
 *
 * Returns:
 *     The summary line, or `""` when the body has no usable line.
 */
export function describeCustomCommand(body: string): string {
    const lines = body.split(/\r?\n/);
    let start = 0;
    if (lines[0]?.trim() === "---") {
        const close = lines.findIndex(
            (line, i) => i > 0 && line.trim() === "---",
        );
        if (close === -1) return "";
        start = close + 1;
    }
    for (let i = start; i < lines.length; i += 1) {
        const trimmed = (lines[i] ?? "").trim();
        if (!trimmed) continue;
        const stripped = trimmed
            .replace(/^[#>*`\s]+/, "")
            .replace(/[*`]/g, "")
            .replace(/\s+/g, " ")
            .trim();
        return stripped.slice(0, 80);
    }
    return "";
}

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
        (match: string, braced: string | undefined, digits: string | undefined) => {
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
