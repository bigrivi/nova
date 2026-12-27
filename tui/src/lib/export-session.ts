/** Export the open session to a file: `/export [md|jsonl] [path]`.
 *
 *  Same shape as the other `*OpenSession` helpers: the return value is the
 *  line the toast shows, and a backend refusal throws to the caller. The
 *  server's Content-Disposition filename wins; without one the name is
 *  rebuilt from the tab title with the backend's slug rule.
 */
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, join } from "node:path";
import { exportSession } from "../api/session-actions.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { WORKSPACE_DIR } from "../workspace.ts";

export type ExportFormat = "md" | "jsonl";

/** First token `md`/`jsonl` is the format; the rest (joined) is the path. */
export function parseExportArgs(args: string): {
    format: ExportFormat;
    path?: string;
} {
    const tokens = args.trim().split(/\s+/).filter(Boolean);
    const first = tokens[0]?.toLowerCase();
    if (first === "md" || first === "jsonl") {
        const path = tokens.slice(1).join(" ");
        return { format: first, path: path || undefined };
    }
    const path = tokens.join(" ");
    return { format: "md", path: path || undefined };
}

/** Backend slug rule: lowercased, hyphenated, 40 chars; else short id. */
export function slugifySessionTitle(
    title: string | null | undefined,
    sessionId: string,
): string {
    // ASCII-only, mirroring the backend slug that rides in the
    // Content-Disposition header; an all-CJK title falls back to the id.
    const slug = (title ?? "")
        .toLowerCase()
        .replace(/[^0-9a-z]+/g, "-")
        .replace(/^-+|-+$/g, "")
        .slice(0, 40)
        .replace(/-+$/g, "");
    return slug || sessionId.slice(0, 8) || "session";
}

/** Returns the line to show the user; throws when the backend refuses. */
export async function exportOpenSession(
    args: string,
    workspaceDir: string = WORKSPACE_DIR,
): Promise<string> {
    const { sessionId } = useChatStore.getState();
    if (!sessionId) return "Nothing to export: no open session";

    const { format, path } = parseExportArgs(args);
    const result = await exportSession(sessionId, format);

    const tabTitle = useTabStore
        .getState()
        .tabs.find((tab) => tab.sessionId === sessionId)?.title;
    const filename =
        result.filename ??
        `${slugifySessionTitle(tabTitle, sessionId)}.${format}`;
    const target = path
        ? isAbsolute(path)
            ? path
            : join(workspaceDir, path)
        : join(workspaceDir, filename);

    await mkdir(dirname(target), { recursive: true });
    await writeFile(target, result.text, "utf-8");
    return `Exported session to ${target}`;
}
