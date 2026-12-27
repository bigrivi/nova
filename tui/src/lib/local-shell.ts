/** Local `!cmd` execution: run a shell line in the workspace, capture output. */

export const LOCAL_SHELL_TIMEOUT_MS = 120_000;
export const LOCAL_SHELL_MAX_OUTPUT = 30_000;

export type LocalShellResult = {
    stdout: string;
    stderr: string;
    exitCode: number;
    truncated: boolean;
};

/** Minimal subprocess surface used here; Bun's Subprocess satisfies it. */
export type SpawnedProcess = {
    stdout: ReadableStream<Uint8Array>;
    stderr: ReadableStream<Uint8Array>;
    exited: Promise<number>;
    kill: () => void;
};

export type SpawnFn = (
    argv: string[],
    options: { cwd: string; stdin: "ignore"; stdout: "pipe"; stderr: "pipe" },
) => SpawnedProcess;

/** Shell invocation for a one-line command on *platform*. */
export function shellArgv(
    command: string,
    platform: string = process.platform,
): string[] {
    return platform === "win32"
        ? ["cmd.exe", "/c", command]
        : ["/bin/sh", "-c", command];
}

function defaultSpawn(argv: string[], options: Parameters<SpawnFn>[1]): SpawnedProcess {
    return Bun.spawn(argv, options) as unknown as SpawnedProcess;
}

/** Parse a `!command` line; null when *value* is not a bang command. */
export function parseBangCommand(value: string): string | null {
    const trimmed = value.trim();
    if (!trimmed.startsWith("!") || trimmed.startsWith("!=")) return null;
    const command = trimmed.slice(1).trim();
    return command ? command : null;
}

/** Merge stdout/stderr, keeping only the tail when over *limit* characters. */
export function mergeShellOutput(
    stdout: string,
    stderr: string,
    limit: number = LOCAL_SHELL_MAX_OUTPUT,
): { output: string; truncated: boolean } {
    const merged = [stdout, stderr].filter(Boolean).join("\n");
    if (merged.length <= limit) return { output: merged, truncated: false };
    return {
        output: `... (truncated)\n${merged.slice(-limit)}`,
        truncated: true,
    };
}

/** The message sent to the model for a finished `!cmd`. */
export function formatShellResult(command: string, result: LocalShellResult): string {
    const { output } = mergeShellOutput(result.stdout, result.stderr);
    const body = result.truncated && !output.startsWith("... (truncated)")
        ? `... (truncated)\n${output.slice(-LOCAL_SHELL_MAX_OUTPUT)}`
        : output;
    return `Ran shell command \`${command}\` (exit ${result.exitCode}):\n\n${body || "(no output)"}`;
}

/**
 * Run *command* in *cwd* via the platform shell, capturing combined output.
 *
 * Args:
 *   command: Shell line to run (without the leading `!`).
 *   cwd: Working directory for the command.
 *   spawn: Subprocess factory; injectable for tests.
 *   timeoutMs: Kill the process after this long.
 *
 * Returns:
 *   Captured stdout/stderr, exit code, and whether output was truncated.
 *
 * Raises:
 *   Whatever the spawn implementation throws (e.g. shell binary missing).
 */
export async function runLocalCommand(
    command: string,
    cwd: string,
    spawn: SpawnFn = defaultSpawn,
    timeoutMs: number = LOCAL_SHELL_TIMEOUT_MS,
): Promise<LocalShellResult> {
    const proc = spawn(shellArgv(command), {
        cwd,
        stdin: "ignore",
        stdout: "pipe",
        stderr: "pipe",
    });
    const timer = setTimeout(() => {
        try {
            proc.kill();
        } catch {
            // Already gone; `exited` still settles below.
        }
    }, timeoutMs);
    try {
        const [stdout, stderr, exitCode] = await Promise.all([
            new Response(proc.stdout).text(),
            new Response(proc.stderr).text(),
            proc.exited,
        ]);
        const { truncated } = mergeShellOutput(stdout, stderr);
        return { stdout, stderr, exitCode, truncated };
    } finally {
        clearTimeout(timer);
    }
}
