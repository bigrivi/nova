/** Open a URL in the platform's default browser, detached from the TUI. */

export type SpawnCommand = (command: string[]) => boolean;

/** The opener invocation for *platform*, or null where none is known. */
export function openerCommand(
    url: string,
    platform: string = process.platform,
): string[] | null {
    if (platform === "darwin") return ["open", url];
    if (platform === "win32") return ["cmd", "/c", "start", "", url];
    if (platform.startsWith("linux")) return ["xdg-open", url];
    return null;
}

function defaultSpawn(command: string[]): boolean {
    const proc = Bun.spawn(command, {
        stdin: "ignore",
        stdout: "ignore",
        stderr: "ignore",
    });
    proc.unref();
    return true;
}

/**
 * Open *url* in the default browser.
 *
 * Args:
 *   url: The URL to open.
 *   platform: `process.platform`, injectable for tests.
 *   spawnCommand: Runs the opener detached; injectable for tests.
 *
 * Returns:
 *   True when the opener was spawned, false on any failure. Never throws.
 */
export function openExternalUrl(
    url: string,
    platform: string = process.platform,
    spawnCommand: SpawnCommand = defaultSpawn,
): boolean {
    const command = openerCommand(url, platform);
    if (!command) return false;
    try {
        return spawnCommand(command);
    } catch {
        return false;
    }
}
