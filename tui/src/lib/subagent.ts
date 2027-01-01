/** Parse the header the backend writes for a server-injected sub-agent report. */
export type SubagentStatus = "done" | "error";

export type SubagentNotice = {
    target: string;
    status: SubagentStatus;
    task: string;
};

const HEADER =
    /^\[subagent:(.+?)\s+status=(done|error)\](?:[ \t]+([^\r\n]*))?(?:\r?\n)?/;

/**
 * Read the sub-agent header, ignoring the body.
 *
 * This only parses; whether a message *is* a sub-agent notice is decided by the
 * server-set `variant`, so text a user pasted cannot be mistaken for one.
 */
export function parseSubagentNotice(text: string): SubagentNotice | null {
    const match = HEADER.exec(text);
    if (!match) return null;
    const target = match[1]?.trim() ?? "";
    if (!target) return null;
    return {
        target,
        status: match[2] === "error" ? "error" : "done",
        task: match[3]?.trim() ?? "",
    };
}

/** A mid-run report a sub-agent steers back to its parent. */
export type SubagentReport = {
    target: string;
    reportId: string;
    title: string;
};

const REPORT_HEADER = /^\[subagent-report(?:\s+([^\]]*))?\]/;
const SHORT_ID = /^[0-9a-fA-F]{8}$/;

/**
 * Read a mid-run sub-agent report header, anchored at the start of the text.
 *
 * Legacy persisted form puts the body right after `]:` on the same line;
 * the current form puts an optional single-line title there instead and the
 * body on the following lines. Bracket tokens are `[target, shortId]` or a
 * single token: an 8-hex-char id, else a target name. The body is not
 * returned: notices never render it.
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
        return { target, reportId, title: "" };
    }
    const newline = rest.indexOf("\n");
    const title =
        newline === -1 ? rest.trim() : rest.slice(0, newline).trim();
    return { target, reportId, title };
}

/**
 * Fill a report's missing target/title from the task whose child session id
 * starts with the report id (the legacy form carries only the short id).
 */
export function resolveReportIdentity(
    report: SubagentReport,
    tasks: readonly {
        metadata?: {
            target?: unknown;
            task_title?: unknown;
            child_session_id?: unknown;
        };
    }[],
): { target: string; title: string } {
    let { target, title } = report;
    if (!report.reportId) return { target, title };
    const task = tasks.find((candidate) => {
        const childId = candidate.metadata?.child_session_id;
        return typeof childId === "string" && childId.startsWith(report.reportId);
    });
    const metadata = task?.metadata;
    if (!metadata) return { target, title };
    if (!target && typeof metadata.target === "string") {
        target = metadata.target;
    }
    if (!title && typeof metadata.task_title === "string") {
        title = metadata.task_title;
    }
    return { target, title };
}
