/** `/worktree`: list and remove git worktrees from the TUI.

    The TUI workspace is process-level (`WORKSPACE_DIR`), so entering a
    worktree in-page would need a process restart: `create` only prints the
    `nova -w <name>` command that does it. Listing and removal run git
    directly (the existing `git-branch.ts` convention); parsing and the
    removal decision are pure so tests inject a fake exec.
*/
import { WORKSPACE_DIR } from "../workspace.ts";

export type WorktreeEntry = {
    path: string;
    branch: string;
    head: string;
    bare: boolean;
};

export type GitExec = (
    args: string[],
    cwd: string,
) => { exitCode: number; stdout: string; stderr: string };

const defaultExec: GitExec = (args, cwd) => {
    try {
        const result = Bun.spawnSync(["git", ...args], {
            cwd,
            stdout: "pipe",
            stderr: "pipe",
        });
        const decode = (bytes: Uint8Array | undefined): string =>
            bytes ? new TextDecoder().decode(bytes) : "";
        return {
            exitCode: result.exitCode ?? 1,
            stdout: decode(result.stdout),
            stderr: decode(result.stderr),
        };
    } catch (err) {
        return { exitCode: 1, stdout: "", stderr: String(err) };
    }
};

/** Parse `git worktree list --porcelain` output into entries. */
export function parseWorktreePorcelain(text: string): WorktreeEntry[] {
    const entries: WorktreeEntry[] = [];
    let current: Partial<WorktreeEntry> = {};
    const flush = (): void => {
        if (current.path) {
            entries.push({
                path: current.path,
                branch: current.branch ?? "",
                head: current.head ?? "",
                bare: current.bare ?? false,
            });
        }
        current = {};
    };
    for (const line of text.split("\n")) {
        if (!line.trim()) {
            flush();
            continue;
        }
        const split = line.indexOf(" ");
        const key = split >= 0 ? line.slice(0, split) : line;
        const value = split >= 0 ? line.slice(split + 1) : "";
        if (key === "worktree") current.path = value.trim();
        else if (key === "branch")
            current.branch = value.trim().replace(/^refs\/heads\//, "");
        else if (key === "HEAD") current.head = value.trim();
        else if (key === "bare") current.bare = true;
    }
    flush();
    return entries;
}

/** One display line per entry; the entry at `currentPath` is marked `*`. */
export function formatWorktreeList(
    entries: WorktreeEntry[],
    currentPath: string,
): string {
    if (entries.length === 0) return "No worktrees found.";
    return entries
        .map((entry) => {
            const mark = entry.path === currentPath ? "* " : "  ";
            const branch = entry.bare
                ? "(bare)"
                : entry.branch || entry.head.slice(0, 8) || "(detached)";
            return `${mark}${branch}  ${entry.path}`;
        })
        .join("\n");
}

/** Flatten a worktree name the way the backend does (`feat/auth` -> `feat+auth`). */
export function flattenWorktreeName(name: string): string {
    return name.trim().replaceAll("/", "+");
}

/** The entry a `remove <name>` argument refers to, by branch or final path segment. */
export function findWorktree(
    entries: WorktreeEntry[],
    name: string,
): WorktreeEntry | null {
    const flat = flattenWorktreeName(name);
    const branch = `worktree-${flat}`;
    return (
        entries.find((entry) => entry.branch === branch) ??
        entries.find(
            (entry) =>
                entry.branch === flat ||
                entry.path.replace(/\/+$/, "").split("/").pop() === flat,
        ) ??
        null
    );
}

/** Whether removal may proceed; a dirty worktree refuses (fail-closed). */
export function removeRefusal(statusPorcelain: string): string | null {
    return statusPorcelain.trim()
        ? "Refusing to remove: worktree has uncommitted changes. Commit or discard them first."
        : null;
}

export const WORKTREE_USAGE =
    "Usage: /worktree [list] | create <name> | remove <name>";

type Deps = { cwd?: string; exec?: GitExec };

/** Run `/worktree ...`; the return value is the toast line, refusals included. */
export function worktreeOpenSession(
    rawArgs: string | undefined,
    deps: Deps = {},
): string {
    const cwd = deps.cwd ?? WORKSPACE_DIR;
    const exec = deps.exec ?? defaultExec;
    const args = (rawArgs ?? "").trim();
    const [verbRaw, ...rest] = args ? args.split(/\s+/) : [];
    const verb = (verbRaw ?? "").toLowerCase();
    const name = rest.join(" ").trim();

    if (!args || verb === "list") {
        const listed = exec(["worktree", "list", "--porcelain"], cwd);
        if (listed.exitCode !== 0) {
            return `Not a git repository (or git failed): ${listed.stderr.trim() || "git worktree list failed"}`;
        }
        return formatWorktreeList(parseWorktreePorcelain(listed.stdout), cwd);
    }

    if (verb === "create") {
        if (!name) return WORKTREE_USAGE;
        return `To enter a new worktree, restart with: nova -w ${name} (the TUI workspace cannot switch in-page)`;
    }

    if (verb === "remove") {
        if (!name) return WORKTREE_USAGE;
        const listed = exec(["worktree", "list", "--porcelain"], cwd);
        if (listed.exitCode !== 0) {
            return `Not a git repository (or git failed): ${listed.stderr.trim() || "git worktree list failed"}`;
        }
        const entry = findWorktree(parseWorktreePorcelain(listed.stdout), name);
        if (!entry) return `No worktree matching '${name}'`;
        if (entry.bare) return "Refusing to remove a bare repository entry.";
        const status = exec(["status", "--porcelain"], entry.path);
        if (status.exitCode !== 0) {
            return `Refusing to remove: cannot verify ${entry.path} is clean (${status.stderr.trim()})`;
        }
        const refusal = removeRefusal(status.stdout);
        if (refusal) return refusal;
        const removed = exec(["worktree", "remove", entry.path], cwd);
        if (removed.exitCode !== 0) {
            return `git worktree remove failed: ${removed.stderr.trim()}`;
        }
        if (entry.branch) {
            exec(["branch", "-D", entry.branch], cwd);
        }
        return `Removed worktree ${entry.branch || entry.path}`;
    }

    return WORKTREE_USAGE;
}
