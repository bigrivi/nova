/** Parse the header the backend writes for a server-injected sub-agent report. */
export type SubagentNotice = {
    target: string;
    status: "done" | "error";
    task: string;
};

const HEADER =
    /^\[subagent:(.+?)\s+status=(done|error)\](?:[ \t]+([^\r\n]*))?/;

/**
 * Read the sub-agent header, ignoring the body.
 *
 * The optional task title is single-line text after `]` on the header line,
 * separated by spaces or tabs; the body starts on the following line.
 *
 * This only parses; whether a message *is* a sub-agent notice is decided by
 * the server-set `variant`, so text a user pasted cannot be mistaken for one.
 */
export function parseSubagentNotice(text: string): SubagentNotice | null {
    const match = HEADER.exec(text);
    if (!match) return null;
    const target = match[1]?.trim() ?? "";
    if (!target) return null;
    return {
        target,
        status: match[2] === "error" ? "error" : "done",
        task: (match[3] ?? "").trim(),
    };
}
