/** Session loop: a prompt the server repeats on an interval or self-paced.
 *
 *  Same shape as `goal.ts`: thin HTTP wrappers plus one `*OpenSession`
 *  helper whose return value is the toast line; a backend refusal throws
 *  so `detail` reaches the toast verbatim.
 */
import { jsonInit, request } from "../api/client.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useLoopStore } from "../stores/loop-store.ts";

export const LOOP_USAGE =
    "Usage: /loop [interval] [prompt] [--times N] [--later] [--forever] [--until <condition>] [--until-cmd <command>]";

export type LoopMode = "fixed" | "selfpace";
export type LoopStatus = "active" | "paused" | "complete" | "exhausted" | "expired";

export type Loop = {
    id: string;
    session_id: string;
    prompt: string;
    mode: LoopMode;
    interval_seconds: number | null;
    ticks: number;
    max_ticks: number;
    times_limit: number | null;
    until_condition: string;
    until_command: string;
    forever: boolean;
    status: LoopStatus;
    next_run_at: number | null;
    last_run_at: number | null;
    last_status: string;
    last_error: string;
    quiet_streak: number;
    created_at: number;
    updated_at: number;
    expires_at: number | null;
};

export type LoopResponse = { loop: Loop | null };

export type LoopSetPayload = {
    action: "set";
    prompt: string;
    interval_seconds: number | null;
    times_limit: number | null;
    until_condition?: string;
    until_command?: string;
    forever?: boolean;
    later?: boolean;
};

export type LoopAction = "pause" | "resume" | "stop";

/** Read the session's loop; null when it has none. */
export async function getLoop(sessionId: string): Promise<LoopResponse> {
    return request<LoopResponse>(
        `/api/sessions/${encodeURIComponent(sessionId)}/loop`,
    );
}

/** Set (replace) the session's loop; throws the backend's `detail`. */
export async function setLoop(
    sessionId: string,
    payload: LoopSetPayload,
): Promise<{ loop: Loop }> {
    return request<{ loop: Loop }>(
        `/api/sessions/${encodeURIComponent(sessionId)}/loop`,
        jsonInit("POST", payload),
    );
}

/** Pause, resume, or stop the session's loop. */
export async function loopAction(
    sessionId: string,
    action: LoopAction,
): Promise<LoopResponse> {
    return request<LoopResponse>(
        `/api/sessions/${encodeURIComponent(sessionId)}/loop`,
        jsonInit("POST", { action }),
    );
}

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
export function parseLoopSetArgs(rawArgs: string): LoopSetPayload {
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

    const payload: LoopSetPayload = {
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
function tickBudget(loop: Loop): string {
    if (loop.max_ticks > 0) return `${loop.ticks}/${loop.max_ticks}`;
    if (loop.times_limit !== null) return `${loop.ticks}/${loop.times_limit}`;
    return `${loop.ticks}/∞`;
}

/** Multi-line status summary for `status` and toasts after an action. */
export function formatLoop(loop: Loop): string {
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

/** One-line summary right after a `set`: what was armed, about to start. */
function formatStarting(loop: Loop): string {
    return loop.mode === "fixed" && loop.interval_seconds !== null
        ? `Loop ${formatDuration(loop.interval_seconds)} · starting`
        : "Loop self-paced · starting";
}

/** Run `/loop ...` against the open session; throws when the backend refuses. */
export async function loopOpenSession(
    rawArgs: string | undefined,
): Promise<string> {
    const args = (rawArgs ?? "").trim();
    const sessionId: string | null = useChatStore.getState().sessionId;
    const lowered = args.toLowerCase();

    if (!sessionId) {
        if (lowered === "status") return "No loop in this session.";
        if (lowered === "pause" || lowered === "resume" || lowered === "stop") {
            return `Nothing to ${lowered}: no loop in this session.`;
        }
        return "Send a message first: loops run in a session.";
    }

    if (lowered === "status") {
        const { loop } = await getLoop(sessionId);
        useLoopStore.getState().setLoop(sessionId, loop);
        return loop ? formatLoop(loop) : "No loop in this session.";
    }

    if (lowered === "pause" || lowered === "resume" || lowered === "stop") {
        const { loop } = await loopAction(sessionId, lowered);
        useLoopStore.getState().setLoop(sessionId, loop);
        if (lowered === "stop") return loop ? formatLoop(loop) : "Loop stopped";
        if (!loop) return lowered === "pause" ? "Loop paused" : "Loop active";
        return formatLoop(loop);
    }

    const { loop } = await setLoop(sessionId, parseLoopSetArgs(args));
    useLoopStore.getState().setLoop(sessionId, loop);
    return formatStarting(loop);
}
