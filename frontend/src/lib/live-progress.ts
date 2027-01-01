import { useEffect, useState } from "react";

// Same shape as the completed-step header ("Thought for 4.6s" / "1m 40s"), so
// the live readout morphs into the final one instead of inventing a format.
export function formatLiveElapsed(ms: number): string {
    if (ms < 1000) return `${ms}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
    const m = Math.floor(ms / 60000);
    const s = Math.floor((ms % 60000) / 1000);
    return `${m}m ${s}s`;
}

// A resumed message can carry a createdAt from long ago (or a fixture epoch);
// showing days of "elapsed" would read as broken rather than stuck.
const MAX_LIVE_ELAPSED_MS = 24 * 60 * 60 * 1000;

export function liveElapsedMs(createdAt: unknown, now: number): number | null {
    const start =
        createdAt instanceof Date
            ? createdAt.getTime()
            : typeof createdAt === "number"
              ? createdAt
              : typeof createdAt === "string"
                ? Date.parse(createdAt)
                : NaN;
    if (!Number.isFinite(start) || !Number.isFinite(now)) return null;
    const diff = now - start;
    return diff < 0 || diff > MAX_LIVE_ELAPSED_MS ? null : diff;
}

export function useLiveElapsed(
    active: boolean,
    createdAt: unknown,
): number | null {
    const [now, setNow] = useState(() => Date.now());
    const valid = liveElapsedMs(createdAt, Date.now()) !== null;
    useEffect(() => {
        if (!active || !valid) return;
        setNow(Date.now());
        const id = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(id);
    }, [active, valid, createdAt]);
    return active ? liveElapsedMs(createdAt, now) : null;
}
