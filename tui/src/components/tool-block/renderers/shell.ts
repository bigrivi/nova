import { backtick, RESULT_LIMITS, sanitizeInline, tailLines, cleanLines } from "../format/text.ts";
import type { RenderCtx, ResultView, ToolRenderer } from "../types.ts";

type ShellArgs = { command?: string; script_path?: string };

function parseArgs(raw: Record<string, unknown> | null): ShellArgs | null {
    if (raw === null) return {};
    return raw;
}

/** Shebang and `set -…` lines: they say nothing about what the script does. */
const PREAMBLE = /^(?:#!.*|set\s+-[^;&|]*)$/;

function firstMeaningfulLine(command: string): string {
    const lines = command
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
    return lines.find((line) => !PREAMBLE.test(line)) ?? lines[0] ?? "";
}

function subject(args: ShellArgs): string {
    if (typeof args.command === "string" && args.command.trim()) {
        const collapsed = sanitizeInline(firstMeaningfulLine(args.command));
        return args.command.includes("\n") ? `${collapsed}…` : collapsed;
    }
    if (typeof args.script_path === "string" && args.script_path.trim()) {
        return sanitizeInline(args.script_path);
    }
    return "inline code";
}

function exitCode(ctx: RenderCtx<ShellArgs>): number | undefined {
    const source = `${ctx.error ?? ""}\n${ctx.outputText}`;
    const match = source.match(/exited with code (\d+)/i);
    return match ? Number(match[1]) : undefined;
}

function result(ctx: RenderCtx<ShellArgs>): ResultView {
    const lines = cleanLines(ctx.outputText);
    if (ctx.status === "running") {
        const tail = tailLines(ctx.outputText, 2);
        return tail.length > 0
            ? { kind: "lines", lines: tail, hiddenAt: "bottom", limit: RESULT_LIMITS.shellOk }
            : { kind: "none" };
    }
    if (lines.length === 0) return { kind: "none" };
    if (lines.length <= RESULT_LIMITS.shellOk) {
        return { kind: "lines", lines, hiddenAt: "bottom", limit: RESULT_LIMITS.shellOk };
    }
    return {
        kind: "lines",
        lines: tailLines(ctx.outputText, RESULT_LIMITS.expandedMax),
        hiddenAt: "top",
        limit: RESULT_LIMITS.shellOk,
    };
}

export const shellRenderer: ToolRenderer<ShellArgs> = {
    parseArgs,
    verbs: { running: "Running", done: "Ran", error: "Failed to run" },
    sourceOnExpandOnly: true,
    subject,
    // A one-line command is already the header; a script needs the body.
    source: (args) =>
        typeof args.command === "string" && args.command.includes("\n")
            ? cleanLines(args.command)
            : null,
    meta: (ctx) => {
        const code = exitCode(ctx);
        return code !== undefined && code !== 0 ? `exit ${code}` : undefined;
    },
    result,
    blockedTitle: (args) => `Waiting for approval — Run ${backtick(subject(args))}`,
};

type CodeRunArgs = ShellArgs & { code?: string; description?: string };

/** First non-empty snippet line: the smallest thing that tells two snippets apart. */
function codeLead(code: string): string {
    const line = code.split(/\r?\n/).find((candidate) => candidate.trim());
    return line === undefined ? "" : sanitizeInline(line);
}

export const codeRunRenderer: ToolRenderer<CodeRunArgs> = {
    ...shellRenderer,
    sourceOnExpandOnly: false,
    verbs: { running: "Running", done: "Ran", error: "Failed to run" },
    subject: (args) => {
        const description =
            typeof args.description === "string" ? sanitizeInline(args.description) : "";
        if (description) return description;
        const lead = typeof args.code === "string" ? codeLead(args.code) : "";
        if (lead) return lead;
        if (typeof args.script_path === "string" && args.script_path.trim()) {
            return sanitizeInline(args.script_path);
        }
        return "inline code";
    },
    source: (args) =>
        typeof args.code === "string" && args.code.trim() ? cleanLines(args.code) : null,
};
