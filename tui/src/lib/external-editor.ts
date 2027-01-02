/** Edit composer text in the user's $VISUAL/$EDITOR while the TUI is suspended. */
import { readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export type EditorEnv = {
    VISUAL?: string | undefined;
    EDITOR?: string | undefined;
};

/** Editor command to use: $VISUAL, then $EDITOR, then `vi`. */
export function pickEditor(env: EditorEnv): string {
    return env.VISUAL?.trim() || env.EDITOR?.trim() || "vi";
}

function defaultSpawnEditor(editor: string, filePath: string): number {
    const argv =
        process.platform === "win32"
            ? ["cmd.exe", "/c", `${editor} "${filePath}"`]
            : ["/bin/sh", "-c", `${editor} "$@"`, "nova-editor", filePath];
    // Null exitCode means the editor was killed by a signal; treat it as a
    // non-zero exit (cancelled), matching worktree.ts.
    return (
        Bun.spawnSync(argv, {
            stdin: "inherit",
            stdout: "inherit",
            stderr: "inherit",
        }).exitCode ?? 1
    );
}

export type ExternalEditorDeps = {
    env?: EditorEnv;
    /** Runs the editor on *filePath* with inherited stdio; returns its exit code. */
    spawnEditor?: (editor: string, filePath: string) => number;
    tmpDir?: string;
    suspend?: () => Promise<void>;
    resume?: () => Promise<void>;
};

/**
 * Open *original* in an external editor and return the edited text.
 *
 * The temp file lives in the OS temp dir and is always removed. Suspend runs
 * before the editor and resume after it, even when the editor fails to spawn.
 *
 * Returns:
 *   The edited text, or null when the editor exited non-zero (cancelled).
 */
export async function editTextInExternalEditor(
    original: string,
    deps: ExternalEditorDeps = {},
): Promise<string | null> {
    const editor = pickEditor(deps.env ?? (process.env as EditorEnv));
    const spawnEditor = deps.spawnEditor ?? defaultSpawnEditor;
    const filePath = join(
        deps.tmpDir ?? tmpdir(),
        `nova-composer-${process.pid}-${Date.now()}.txt`,
    );
    writeFileSync(filePath, original, "utf8");
    try {
        let exitCode = 1;
        await deps.suspend?.();
        try {
            exitCode = spawnEditor(editor, filePath);
        } finally {
            await deps.resume?.();
        }
        if (exitCode !== 0) return null;
        return readFileSync(filePath, "utf8");
    } finally {
        try {
            unlinkSync(filePath);
        } catch {
            // Best-effort cleanup; the OS reaps the temp dir eventually.
        }
    }
}
