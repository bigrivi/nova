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

/** A mid-run report a sub-agent steers back to its parent. */
export type SubagentReport = {
    target: string;
    reportId: string;
    title: string;
    body: string;
};

const REPORT_HEADER = /^\[subagent-report(?:\s+([^\]]*))?\]/;
const SHORT_ID = /^[0-9a-fA-F]{8}$/;

/**
 * Read a mid-run sub-agent report header, anchored at the start of the text.
 *
 * Legacy persisted form puts the body right after `]:` on the same line;
 * the current form puts an optional single-line title there instead and the
 * body on the following lines. Bracket tokens are `[target, shortId]` or a
 * single token: an 8-hex-char id, else a target name. An empty body still
 * parses, as long as the bracket header is present.
 */
export function parseSubagentReport(text: string): SubagentReport | null {
    const match = REPORT_HEADER.exec(text);
    if (!match) return null;
    const tokens = (match[1] ?? "").trim().split(/\s+/).filter(Boolean);
    if (tokens.length === 0) return null;
    let target = "";
    let reportId = "";
    if (tokens.length >= 2) {
        target = tokens[0] as string;
        reportId = tokens[1] as string;
    } else if (SHORT_ID.test(tokens[0] as string)) {
        reportId = tokens[0] as string;
    } else {
        target = tokens[0] as string;
    }
    const rest = text.slice(match[0].length);
    if (rest.startsWith(":")) {
        let body = rest.slice(1);
        if (body.startsWith(" ")) body = body.slice(1);
        return { target, reportId, title: "", body };
    }
    const newline = rest.indexOf("\n");
    if (newline === -1) {
        return { target, reportId, title: rest.trim(), body: "" };
    }
    return {
        target,
        reportId,
        title: rest.slice(0, newline).trim(),
        body: rest.slice(newline + 1).replace(/^(?:[ \t]*\r?\n)+/, ""),
    };
}

/** Minimal structural view of a background task, for identity lookup. */
export type ReportTaskLike = {
    metadata?: Record<string, unknown>;
};

/**
 * Fill missing target/title from the background task whose child session id
 * starts with the report's short id. Parsed non-empty values win; without a
 * matching task the parsed values are returned unchanged.
 */
export function resolveReportIdentity(
    report: { target: string; reportId: string; title: string },
    tasksById: Record<string, ReportTaskLike>,
): { target: string; title: string } {
    const { target, reportId, title } = report;
    if (!reportId || (target && title)) return { target, title };
    for (const task of Object.values(tasksById)) {
        const childSessionId = task.metadata?.child_session_id;
        if (typeof childSessionId !== "string") continue;
        if (!childSessionId.startsWith(reportId)) continue;
        const metadataTarget = task.metadata?.target;
        const metadataTitle = task.metadata?.task_title;
        return {
            target:
                target || (typeof metadataTarget === "string" ? metadataTarget : ""),
            title:
                title || (typeof metadataTitle === "string" ? metadataTitle : ""),
        };
    }
    return { target, title };
}
