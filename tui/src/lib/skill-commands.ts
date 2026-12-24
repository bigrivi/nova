/** Nova skills as slash commands: `SKILL.md` files become menu entries.
 *
 *  Project skills (`<workspace>/.nova/skills/`) win over user skills
 *  (`$NOVA_HOME/skills/`, i.e. `~/.nova/skills/`); custom commands win over
 *  both and builtins win over all (enforced in `commands.ts`). Loaded
 *  synchronously and cached module-wide: refresh with
 *  `refreshMenuSkills()` after files change. */
import { readdirSync, readFileSync, type Dirent } from "node:fs";
import { basename, dirname, join } from "node:path";
import { novaHome } from "../api/port.ts";
import { WORKSPACE_DIR } from "../workspace.ts";
import { describeCustomCommand } from "./custom-commands.ts";

export type MenuSkill = {
    id: string;
    name: string;
    description: string;
    body: string;
    dir: string;
};

const MAX_BODY_BYTES = 25000;

let cache: { key: string; skills: MenuSkill[] } | null = null;

/** Drop the loaded-skills cache; the next load re-reads both directories. */
export function refreshMenuSkills(): void {
    cache = null;
}

function skillsDir(root: string, scope: "project" | "user"): string {
    // A caller may pass either the home directory itself or a Nova home
    // (`~/.nova`); accept both so tests can point at either shape.
    if (scope === "user" && basename(root) === ".nova") {
        return join(root, "skills");
    }
    return join(root, ".nova", "skills");
}

function userSkillsDir(opts?: { homeDir?: string }): string {
    if (opts?.homeDir) return skillsDir(opts.homeDir, "user");
    return join(novaHome(), "skills");
}

function stripQuotes(value: string): string {
    const text = value.trim();
    if (
        text.length >= 2 &&
        text[0] === text[text.length - 1] &&
        (text[0] === "'" || text[0] === '"')
    ) {
        return text.slice(1, -1);
    }
    return text;
}

/** Minimal frontmatter parse: top-level `name:`/`description:` only (quotes
 *  stripped); anything else — block scalars, folded continuations — is left
 *  to the body. Returns the body with the frontmatter block removed. */
function parseSkill(
    raw: string,
    fallbackName: string,
): { name: string; description: string; body: string } {
    const lines = raw.split(/\r?\n/);
    let name = "";
    let description = "";
    let body = raw;
    if (lines[0]?.trim() === "---") {
        const close = lines.findIndex(
            (line, i) => i > 0 && line.trim() === "---",
        );
        if (close !== -1) {
            for (const line of lines.slice(1, close)) {
                if (!line.trim() || /^\s/.test(line)) continue;
                const match = /^([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.*)$/.exec(
                    line,
                );
                if (!match) continue;
                const key = (match[1] ?? "").toLowerCase();
                const value = stripQuotes(match[2] ?? "");
                if (key === "name") name = value;
                else if (key === "description") description = value;
            }
            body = lines
                .slice(close + 1)
                .join("\n")
                .replace(/^\n+/, "");
        }
    }
    return {
        name: name || fallbackName,
        description: description || describeCustomCommand(body),
        body,
    };
}

function skillsInDir(dir: string, seen: Set<string>): MenuSkill[] {
    let entries: Dirent[];
    try {
        entries = readdirSync(dir, { withFileTypes: true });
    } catch {
        return [];
    }
    entries.sort((a, b) =>
        a.name.toLowerCase().localeCompare(b.name.toLowerCase()),
    );
    const skills: MenuSkill[] = [];
    for (const entry of entries) {
        if (entry.name.startsWith(".")) continue;
        const path = join(dir, entry.name);
        let skillPath: string;
        let pathName: string;
        if (entry.isDirectory()) {
            let inner: string[];
            try {
                inner = readdirSync(path);
            } catch {
                continue;
            }
            const file = inner.find(
                (name) => name.toLowerCase() === "skill.md",
            );
            if (!file) continue;
            skillPath = join(path, file);
            pathName = entry.name;
        } else if (entry.isFile() && entry.name.toLowerCase().endsWith(".md")) {
            skillPath = path;
            pathName = entry.name.replace(/\.md$/i, "");
        } else {
            continue;
        }
        const id = pathName.trim().toLowerCase();
        if (!id || seen.has(id)) continue;
        let raw: string;
        try {
            raw = readFileSync(skillPath)
                .subarray(0, MAX_BODY_BYTES)
                .toString("utf-8");
        } catch {
            // One unreadable file must not take the rest down with it.
            continue;
        }
        seen.add(id);
        const parsed = parseSkill(raw, pathName);
        skills.push({
            id,
            name: parsed.name,
            description: parsed.description,
            body: parsed.body,
            dir: dirname(skillPath),
        });
    }
    return skills;
}

/**
 * Load menu skills from the project and user skill directories.
 *
 * Supports directory entries (`<id>/SKILL.md`) and flat files (`<id>.md`);
 * project skills win over user skills of the same id. Results are cached by
 * the directory pair; call `refreshMenuSkills()` to reload. Missing
 * directories yield an empty list for that scope.
 *
 * Args:
 *     opts: Optional roots. `workspaceDir` defaults to the resolved workspace
 *         and `homeDir` to the home directory (a `.nova` directory is also
 *         accepted, matching `novaHome()`).
 *
 * Returns:
 *     Project skills followed by user skills, de-duplicated by id.
 */
export function loadMenuSkills(opts?: {
    workspaceDir?: string;
    homeDir?: string;
}): MenuSkill[] {
    const projectDir = skillsDir(
        opts?.workspaceDir ?? WORKSPACE_DIR,
        "project",
    );
    const userDir = userSkillsDir(opts);
    const key = `${projectDir}\0${userDir}`;
    if (cache?.key === key) return cache.skills;
    const seen = new Set<string>();
    const skills = [
        ...skillsInDir(projectDir, seen),
        ...skillsInDir(userDir, seen),
    ];
    cache = { key, skills };
    return skills;
}

/** Find a loaded menu skill by id (case-insensitive; a leading `/` or
 *  `skill:` prefix is tolerated). */
export function findMenuSkill(id: string): MenuSkill | undefined {
    const wanted = id
        .trim()
        .replace(/^\//, "")
        .replace(/^skill:/i, "")
        .toLowerCase();
    if (!wanted) return undefined;
    return loadMenuSkills().find((skill) => skill.id === wanted);
}
