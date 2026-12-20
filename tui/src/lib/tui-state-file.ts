/** Private JSON state files under $NOVA_HOME (history, drafts). */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

/** Resolve one state file under the current NOVA_HOME. */
export function statePath(name: string): string {
    return join(process.env.NOVA_HOME || join(homedir(), ".nova"), name);
}

/** Read a JSON object, treating missing or malformed files as empty. */
export function readJsonObject(path: string): Record<string, unknown> {
    try {
        const parsed: unknown = JSON.parse(readFileSync(path, "utf-8"));
        if (parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)) {
            return parsed as Record<string, unknown>;
        }
    } catch {
        // Missing or malformed state is the same as no state.
    }
    return {};
}

/** Atomically write owner-only JSON; failures never break the UI. */
export function writePrivateJson(path: string, value: unknown): void {
    try {
        mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
        const temporary = `${path}.${process.pid}.tmp`;
        writeFileSync(temporary, JSON.stringify(value), { mode: 0o600 });
        renameSync(temporary, path);
    } catch {
        // Persistence is best-effort: a read-only home must not break typing.
    }
}

/** The per-workspace map stored under `cwd` in a state file. */
export function workspaceEntries(
    payload: Record<string, unknown>,
    cwd: string,
): unknown {
    const map = payload.cwd;
    if (map === null || typeof map !== "object" || Array.isArray(map)) {
        return undefined;
    }
    return (map as Record<string, unknown>)[cwd];
}

/** Return a copy of *payload* with one workspace slot replaced. */
export function withWorkspaceEntries(
    payload: Record<string, unknown>,
    cwd: string,
    value: unknown,
): Record<string, unknown> {
    const map =
        payload.cwd !== null &&
        typeof payload.cwd === "object" &&
        !Array.isArray(payload.cwd)
            ? { ...(payload.cwd as Record<string, unknown>) }
            : {};
    map[cwd] = value;
    return { version: 1, ...payload, cwd: map };
}
