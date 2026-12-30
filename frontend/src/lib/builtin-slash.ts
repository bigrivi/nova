import type { NovaGoal, NovaLoop, NovaLoopSetPayload } from "../types/nova";
import type { SlashEntry } from "./slash-command";

/** Built-in composer commands intercepted before custom commands/skills. */
export const BUILTIN_SLASH_COMMANDS = [
    "goal",
    "loop",
    "compact",
    "context",
    "clear",
    "new",
    "btw",
    "pr-comments",
    "diff",
] as const;

export type BuiltinSlashCommand = (typeof BUILTIN_SLASH_COMMANDS)[number];

export type ParsedBuiltinSlash = {
    command: BuiltinSlashCommand;
    /** Raw argument string after the command token (leading space stripped). */
    args: string;
};

const BUILTIN_SET = new Set<string>(BUILTIN_SLASH_COMMANDS);

/**
 * Parse a submitted prompt as a built-in slash command, or null when it is
 * not one (plain text, `skill:`-prefixed, or an unknown/custom name). The
 * argument string passes through untouched beyond trimming its ends, so
 * `/loop` parsing stays with `parseLoopSetArgs`.
 */
export function parseBuiltinSlash(text: string): ParsedBuiltinSlash | null {
    const trimmed = text.trim();
    if (!trimmed.startsWith("/")) {
        return null;
    }
    const space = trimmed.search(/\s/);
    const token = (space === -1 ? trimmed : trimmed.slice(0, space))
        .slice(1)
        .toLowerCase();
    if (!BUILTIN_SET.has(token)) {
        return null;
    }
    return {
        command: token as BuiltinSlashCommand,
        args: space === -1 ? "" : trimmed.slice(space + 1).trim(),
    };
}

/** Usage strings shown for built-ins until the picker translates them. */
const BUILTIN_USAGE: Record<BuiltinSlashCommand, string> = {
    goal: "/goal <objective> | status | pause | resume | clear",
    loop: "/loop [interval] <prompt> [--times N] [--later] [--forever] [--until <cond>] [--until-cmd <cmd>] | status | pause | resume | stop",
    compact: "/compact",
    context: "/context",
    clear: "/clear",
    new: "/new",
    btw: "/btw <question>",
    "pr-comments": "/pr-comments",
    diff: "/diff",
};

/** Menu rows for the built-ins, ahead of custom commands and skills. */
export function builtinSlashEntries(): SlashEntry[] {
    return BUILTIN_SLASH_COMMANDS.map((name) => ({
        kind: "builtin",
        token: name,
        name,
        key: name,
        description: BUILTIN_USAGE[name],
        body: "",
        scope: "builtin",
    }));
}

export function isBuiltinSlashName(name: string): boolean {
    return BUILTIN_SET.has(name.toLowerCase());
}

// ── Loop set-argument parsing (ported from the TUI's parseLoopSetArgs) ──

export const LOOP_USAGE =
    "Usage: /loop [interval] [prompt] [--times N] [--later] [--forever] [--until <condition>] [--until-cmd <command>]";

const UNIT_SECONDS: Record<string, number> = {
    s: 1,
    sec: 1,
    secs: 1,
    second: 1,
    seconds: 1,
    m: 60,
    min: 60,
    mins: 60,
    minute: 60,
    minutes: 60,
    h: 3600,
    hr: 3600,
    hrs: 3600,
    hour: 3600,
    hours: 3600,
    d: 86400,
    day: 86400,
    days: 86400,
};

const DURATION_PART =
    /(\d+(?:\.\d+)?|\.\d+)(seconds|second|secs|sec|s|minutes|minute|mins|min|m|hours|hour|hrs|hr|h|days|day|d)/iy;

/** Parse a whole duration string ("1h30m", "1.5 hours") to seconds, or null. */
export function parseDurationSeconds(text: string): number | null {
    const value = text.trim().toLowerCase();
    if (!value) return null;
    let total = 0;
    let pos = 0;
    while (pos < value.length) {
        DURATION_PART.lastIndex = pos;
        const match = DURATION_PART.exec(value);
        if (!match || match.index !== pos) return null;
        total += Number.parseFloat(match[1]!) * UNIT_SECONDS[match[2]!]!;
        pos = DURATION_PART.lastIndex;
    }
    const seconds = Math.round(total);
    return seconds > 0 ? seconds : null;
}

/** Longest token prefix at `start` that parses as one duration, if any. */
function consumeDurationTokens(
    tokens: string[],
    start: number,
): { seconds: number; consumed: number } | null {
    const max = Math.min(tokens.length - start, 4);
    for (let consumed = max; consumed >= 1; consumed--) {
        const seconds = parseDurationSeconds(
            tokens.slice(start, start + consumed).join(""),
        );
        if (seconds !== null) return { seconds, consumed };
    }
    return null;
}

const LOOP_FLAG_TOKENS = new Set([
    "--times",
    "--later",
    "--forever",
    "--until",
    "--until-cmd",
]);

/** Split `/loop` arguments shell-style: quotes group text and hide flags. */
function tokenizeLoopArgs(raw: string): string[] {
    const tokens: string[] = [];
    let current = "";
    let quote: '"' | "'" | null = null;
    let active = false;
    for (let i = 0; i < raw.length; i++) {
        const ch = raw[i]!;
        if (quote !== null) {
            if (ch === "\\" && quote === '"' && i + 1 < raw.length) {
                current += raw[++i];
                active = true;
                continue;
            }
            if (ch === quote) {
                quote = null;
                continue;
            }
            current += ch;
            active = true;
            continue;
        }
        if (ch === '"' || ch === "'") {
            quote = ch;
            active = true;
            continue;
        }
        if (/\s/.test(ch)) {
            if (active) {
                tokens.push(current);
                current = "";
                active = false;
            }
            continue;
        }
        if (ch === "\\" && i + 1 < raw.length) {
            current += raw[++i];
            active = true;
            continue;
        }
        current += ch;
        active = true;
    }
    if (active) tokens.push(current);
    return tokens;
}

function isKnownLoopFlag(token: string): boolean {
    const lowered = token.toLowerCase();
    return LOOP_FLAG_TOKENS.has(lowered) || lowered.startsWith("--times=");
}

/** Parse `/loop` set arguments into the POST body; throws `LOOP_USAGE`. */
export function parseLoopSetArgs(rawArgs: string): NovaLoopSetPayload {
    let timesLimit: number | null = null;
    let later = false;
    let forever = false;
    let untilCondition = "";
    let untilCommand = "";
    const rest: string[] = [];
    const tokens = tokenizeLoopArgs(rawArgs);
    for (let i = 0; i < tokens.length; i++) {
        const token = tokens[i]!;
        const lowered = token.toLowerCase();
        if (lowered === "--until" || lowered === "--until-cmd") {
            const start = i + 1;
            let end = start;
            while (end < tokens.length && !isKnownLoopFlag(tokens[end]!)) {
                end++;
            }
            const value = tokens.slice(start, end).join(" ").trim();
            if (!value) throw new Error(LOOP_USAGE);
            if (lowered === "--until") {
                untilCondition = value;
            } else {
                untilCommand = value;
            }
            i = end - 1;
        } else if (lowered === "--times") {
            const next = tokens[i + 1];
            if (next === undefined || !/^\d+$/.test(next) || Number(next) <= 0) {
                throw new Error(LOOP_USAGE);
            }
            timesLimit = Number(next);
            i++;
        } else if (lowered.startsWith("--times=")) {
            const value = lowered.slice("--times=".length);
            if (!/^\d+$/.test(value) || Number(value) <= 0) {
                throw new Error(LOOP_USAGE);
            }
            timesLimit = Number(value);
        } else if (lowered === "--later") {
            later = true;
        } else if (lowered === "--forever") {
            forever = true;
        } else {
            rest.push(token);
        }
    }

    let intervalSeconds: number | null = null;
    let promptTokens = rest;
    let leading: { seconds: number; consumed: number } | null = null;
    let leadingStart = 0;
    if (rest[0]?.toLowerCase() === "every") {
        leading = consumeDurationTokens(rest, 1);
        leadingStart = 1;
    }
    if (!leading) {
        leading = consumeDurationTokens(rest, 0);
        leadingStart = 0;
    }
    if (leading) {
        intervalSeconds = leading.seconds;
        promptTokens = rest.slice(leadingStart + leading.consumed);
    } else {
        // Trailing "... every <duration>" clause: strip only a pure suffix.
        for (let i = 0; i + 1 < rest.length; i++) {
            if (rest[i]!.toLowerCase() !== "every") continue;
            const seconds = parseDurationSeconds(rest.slice(i + 1).join(""));
            if (seconds !== null) {
                intervalSeconds = seconds;
                promptTokens = rest.slice(0, i);
                break;
            }
        }
    }

    const prompt = promptTokens.join(" ").trim();
    const payload: NovaLoopSetPayload = {
        action: "set",
        prompt,
        interval_seconds: intervalSeconds,
        times_limit: timesLimit,
    };
    if (untilCondition) payload.until_condition = untilCondition;
    if (untilCommand) payload.until_command = untilCommand;
    if (forever) payload.forever = true;
    if (later) payload.later = true;
    return payload;
}

/** Seconds as the shortest exact unit: `30s`, `5m`, `1h`, `1d`. */
export function formatDuration(totalSeconds: number): string {
    const seconds = Math.round(totalSeconds);
    if (seconds % 86400 === 0 && seconds >= 86400) return `${seconds / 86400}d`;
    if (seconds % 3600 === 0 && seconds >= 3600) return `${seconds / 3600}h`;
    if (seconds % 60 === 0 && seconds >= 60) return `${seconds / 60}m`;
    return `${seconds}s`;
}

/** Tick budget for display: max ticks, else the times limit, else unbounded. */
function tickBudget(loop: NovaLoop): string {
    if (loop.max_ticks > 0) return `${loop.ticks}/${loop.max_ticks}`;
    if (loop.times_limit !== null) return `${loop.ticks}/${loop.times_limit}`;
    return `${loop.ticks}/∞`;
}

/** Multi-line status summary for `status` and toasts after an action. */
export function formatLoop(loop: NovaLoop): string {
    const mode =
        loop.mode === "fixed"
            ? loop.interval_seconds !== null
                ? `fixed ${formatDuration(loop.interval_seconds)}`
                : "fixed"
            : "self-paced";
    const parts = [`Loop ${loop.status}`, mode, tickBudget(loop)];
    if (loop.forever) parts.push("forever");
    if (loop.next_run_at !== null) {
        const remaining = Math.max(
            0,
            Math.round((loop.next_run_at - Date.now()) / 1000),
        );
        parts.push(`next in ${formatDuration(remaining)}`);
    }
    const lines = [
        parts.join(" · "),
        `prompt: ${loop.prompt || "(default task)"}`,
    ];
    if (loop.until_condition) lines.push(`until: ${loop.until_condition}`);
    if (loop.until_command) lines.push(`until-cmd: ${loop.until_command}`);
    if (loop.last_status || loop.last_error) {
        lines.push(
            `last: ${loop.last_status || "-"}${loop.last_error ? ` · ${loop.last_error}` : ""}`,
        );
    }
    return lines.join("\n");
}

/** One line for the toast: status, round count, tokens, and reason if any. */
export function formatGoal(goal: NovaGoal): string {
    const parts = [
        `Goal ${goal.status}`,
        `${goal.rounds}/${goal.max_rounds} rounds`,
    ];
    if (goal.token_budget != null || goal.tokens_used > 0) {
        parts.push(
            `${goal.tokens_used}${goal.token_budget != null ? `/${goal.token_budget}` : ""} tokens`,
        );
    }
    const head = parts.join(" · ");
    return goal.reason ? `${head} — ${goal.reason}` : head;
}
