import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
    LOOP_USAGE,
    formatDuration,
    formatLoop,
    getLoop,
    loopAction,
    loopOpenSession,
    parseLoopSetArgs,
    setLoop,
    type Loop,
} from "./loop.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useLoopStore } from "../stores/loop-store.ts";

type Call = { url: string; init?: RequestInit };

const originalFetch = globalThis.fetch;
let calls: Call[] = [];

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function mockFetch(handler: (call: Call) => Response): void {
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
        const call = { url: String(input), init };
        calls.push(call);
        return Promise.resolve(handler(call));
    }) as typeof fetch;
}

function bodies(): { action?: string }[] {
    return calls.map((call) => JSON.parse(String(call.init?.body ?? "{}")));
}

function loopFixture(overrides: Partial<Loop> = {}): Loop {
    return {
        id: "lp-1",
        session_id: "s1",
        prompt: "poll CI",
        mode: "fixed",
        interval_seconds: 300,
        ticks: 3,
        max_ticks: 100,
        times_limit: null,
        until_condition: "",
        until_command: "",
        forever: false,
        status: "active",
        next_run_at: null,
        last_run_at: null,
        last_status: "",
        last_error: "",
        quiet_streak: 0,
        created_at: 1720000000000,
        updated_at: 1720000000000,
        expires_at: null,
        ...overrides,
    };
}

beforeEach(() => {
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useLoopStore.getState().clear();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useLoopStore.getState().clear();
});

describe("loop API", () => {
    test("getLoop reads the session's loop route", async () => {
        const loop = loopFixture();
        mockFetch(() => jsonResponse({ loop }));

        expect(await getLoop("s1")).toEqual({ loop });
        expect(calls[0]?.url).toEndWith("/api/sessions/s1/loop");
        expect(calls[0]?.init?.method ?? "GET").toBe("GET");
    });

    test("setLoop posts the payload and loopAction posts its verb", async () => {
        mockFetch(() => jsonResponse({ loop: loopFixture() }));

        await setLoop("s1", {
            action: "set",
            prompt: "poll CI",
            interval_seconds: 300,
            times_limit: 10,
        });
        await loopAction("s1", "pause");
        await loopAction("s1", "resume");
        await loopAction("s1", "stop");

        expect(bodies().map((body) => body.action)).toEqual([
            "set",
            "pause",
            "resume",
            "stop",
        ]);
    });

    test("a backend refusal passes detail through as the error", async () => {
        mockFetch(() =>
            jsonResponse({ detail: "interval must be at least 30 seconds" }, 400),
        );

        await expect(
            setLoop("s1", {
                action: "set",
                prompt: "poll CI",
                interval_seconds: 5,
                times_limit: null,
            }),
        ).rejects.toThrow("interval must be at least 30 seconds");
    });
});

describe("parseLoopSetArgs", () => {
    test("a leading duration becomes the interval", () => {
        expect(parseLoopSetArgs("5m poll CI")).toMatchObject({
            prompt: "poll CI",
            interval_seconds: 300,
            times_limit: null,
        });
    });

    test("duration spellings parse to seconds", () => {
        const cases: [string, number][] = [
            ["30s x", 30],
            ["90sec x", 90],
            ["10min x", 600],
            ["2h x", 7200],
            ["1h30m x", 5400],
            ["1.5h x", 5400],
            ["2hours x", 7200],
            ["1d x", 86400],
        ];
        for (const [input, seconds] of cases) {
            expect(parseLoopSetArgs(input).interval_seconds).toBe(seconds);
            expect(parseLoopSetArgs(input).prompt).toBe("x");
        }
    });

    test("a leading every clause becomes the interval", () => {
        expect(parseLoopSetArgs("every 5m poll CI").prompt).toBe("poll CI");
        expect(parseLoopSetArgs("every 5m poll CI").interval_seconds).toBe(300);
        expect(parseLoopSetArgs("every 2 hours poll CI").interval_seconds).toBe(
            7200,
        );
        expect(parseLoopSetArgs("every 2 hours poll CI").prompt).toBe("poll CI");
    });

    test("a trailing every clause is stripped from the prompt", () => {
        const parsed = parseLoopSetArgs("poll CI every 2 hours");
        expect(parsed.prompt).toBe("poll CI");
        expect(parsed.interval_seconds).toBe(7200);
    });

    test("no interval means self-paced", () => {
        const parsed = parseLoopSetArgs("poll CI until green");
        expect(parsed.interval_seconds).toBeNull();
        expect(parsed.prompt).toBe("poll CI until green");
    });

    test("flags may precede or follow the prompt", () => {
        const parsed = parseLoopSetArgs("--times 10 --later 5m poll CI --forever");
        expect(parsed).toMatchObject({
            prompt: "poll CI",
            interval_seconds: 300,
            times_limit: 10,
            later: true,
            forever: true,
        });
    });

    test("unset flags are absent from the payload", () => {
        const parsed = parseLoopSetArgs("poll CI");
        expect("until_condition" in parsed).toBe(false);
        expect("until_command" in parsed).toBe(false);
        expect("forever" in parsed).toBe(false);
        expect("later" in parsed).toBe(false);
    });

    test("--until swallows the rest of the line when no flag follows", () => {
        const parsed = parseLoopSetArgs("5m poll CI --until CI is green");
        expect(parsed.until_condition).toBe("CI is green");
        expect(parsed.times_limit).toBeNull();
        expect(parsed.prompt).toBe("poll CI");
    });

    test("quoted prompt and flag values strip outer quotes", () => {
        const parsed = parseLoopSetArgs(
            '30s "check status --until now" --until-cmd "grep -q READY status.txt" --times 20',
        );
        expect(parsed).toMatchObject({
            prompt: "check status --until now",
            interval_seconds: 30,
            until_command: "grep -q READY status.txt",
            times_limit: 20,
        });
        expect("until_condition" in parsed).toBe(false);
    });

    test("--until stops at the next recognized flag", () => {
        const parsed = parseLoopSetArgs(
            "5m poll CI --until CI is green --times 99",
        );
        expect(parsed.until_condition).toBe("CI is green");
        expect(parsed.times_limit).toBe(99);
        expect(parsed.prompt).toBe("poll CI");
    });

    test("--until-cmd alone sets until_command", () => {
        const parsed = parseLoopSetArgs("poll CI --until-cmd test -f /tmp/ok");
        expect(parsed.until_command).toBe("test -f /tmp/ok");
        expect("until_condition" in parsed).toBe(false);
        expect(parsed.prompt).toBe("poll CI");
    });

    test("--until and --until-cmd coexist in either order", () => {
        const first = parseLoopSetArgs(
            "poll CI --until CI green --until-cmd make check",
        );
        expect(first.until_condition).toBe("CI green");
        expect(first.until_command).toBe("make check");

        const second = parseLoopSetArgs(
            "poll CI --until-cmd make check --until CI green",
        );
        expect(second.until_command).toBe("make check");
        expect(second.until_condition).toBe("CI green");

        const withFlag = parseLoopSetArgs(
            "--until-cmd make check --later poll CI",
        );
        expect(withFlag.until_command).toBe("make check");
        expect(withFlag.later).toBe(true);
        expect(withFlag.prompt).toBe("poll CI");
    });

    test("a missing or non-positive --times value is a usage error", () => {
        expect(() => parseLoopSetArgs("poll CI --times")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --times 0")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --times -1")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --times soon")).toThrow(LOOP_USAGE);
    });

    test("an empty prompt defaults to the default task", () => {
        expect(parseLoopSetArgs("")).toMatchObject({
            prompt: "",
            interval_seconds: null,
            times_limit: null,
        });
        expect(parseLoopSetArgs("5m")).toMatchObject({
            prompt: "",
            interval_seconds: 300,
        });
        expect(parseLoopSetArgs("--later")).toMatchObject({
            prompt: "",
            interval_seconds: null,
            later: true,
        });
    });

    test("only an interval sets a fixed default-task loop", () => {
        expect(parseLoopSetArgs("5m")).toMatchObject({
            prompt: "",
            interval_seconds: 300,
            times_limit: null,
        });
    });

    test("only --times sets a self-paced default-task loop", () => {
        expect(parseLoopSetArgs("--times 3")).toMatchObject({
            prompt: "",
            interval_seconds: null,
            times_limit: 3,
        });
    });

    test("an empty --until condition is a usage error", () => {
        expect(() => parseLoopSetArgs("poll CI --until")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --until ")).toThrow(LOOP_USAGE);
    });

    test("an empty --until-cmd command is a usage error", () => {
        expect(() => parseLoopSetArgs("poll CI --until-cmd")).toThrow(
            LOOP_USAGE,
        );
        expect(() => parseLoopSetArgs("poll CI --until-cmd --times 3")).toThrow(
            LOOP_USAGE,
        );
    });
});

describe("formatLoop and formatDuration", () => {
    test("duration picks the shortest exact unit", () => {
        expect(formatDuration(30)).toBe("30s");
        expect(formatDuration(300)).toBe("5m");
        expect(formatDuration(3600)).toBe("1h");
        expect(formatDuration(86400)).toBe("1d");
        expect(formatDuration(90)).toBe("90s");
    });

    test("fixed loop shows interval, ticks, prompt and last result", () => {
        const text = formatLoop(
            loopFixture({
                last_status: "ok",
                last_error: "still building",
                next_run_at: Date.now() + 120_000,
            }),
        );
        expect(text).toContain("Loop active");
        expect(text).toContain("fixed 5m");
        expect(text).toContain("3/100");
        expect(text).toContain("next in 2m");
        expect(text).toContain("prompt: poll CI");
        expect(text).toContain("last: ok");
        expect(text).toContain("still building");
    });

    test("self-paced with no budget shows the unbounded tick count", () => {
        const text = formatLoop(
            loopFixture({
                mode: "selfpace",
                interval_seconds: null,
                max_ticks: 0,
                times_limit: null,
            }),
        );
        expect(text).toContain("self-paced");
        expect(text).toContain("3/∞");
    });

    test("an empty prompt shows as the default task", () => {
        const text = formatLoop(loopFixture({ prompt: "" }));
        expect(text).toContain("prompt: (default task)");
    });

    test("until-cmd shows alongside until", () => {
        const text = formatLoop(
            loopFixture({
                until_condition: "CI is green",
                until_command: "make check",
            }),
        );
        expect(text).toContain("until: CI is green");
        expect(text).toContain("until-cmd: make check");
    });

    test("a times limit replaces a zero max_ticks budget", () => {
        const text = formatLoop(
            loopFixture({ max_ticks: 0, times_limit: 30 }),
        );
        expect(text).toContain("3/30");
    });
});

describe("loopOpenSession on a draft tab", () => {
    test("status reports no loop and fetches nothing", async () => {
        mockFetch(() => jsonResponse({}));
        expect(await loopOpenSession("status")).toBe("No loop in this session.");
        expect(calls).toHaveLength(0);
    });

    test("bare loop on a draft asks for a message first and fetches nothing", async () => {
        mockFetch(() => jsonResponse({}));
        expect(await loopOpenSession("")).toBe(
            "Send a message first: loops run in a session.",
        );
        expect(await loopOpenSession(undefined)).toBe(
            "Send a message first: loops run in a session.",
        );
        expect(calls).toHaveLength(0);
    });

    test("pause, resume and stop explain there is nothing to act on", async () => {
        mockFetch(() => jsonResponse({}));
        for (const verb of ["pause", "resume", "stop"] as const) {
            expect(await loopOpenSession(verb)).toBe(
                `Nothing to ${verb}: no loop in this session.`,
            );
        }
        expect(calls).toHaveLength(0);
    });

    test("setting a loop asks for a message first", async () => {
        mockFetch(() => jsonResponse({}));
        expect(await loopOpenSession("5m poll CI")).toBe(
            "Send a message first: loops run in a session.",
        );
        expect(calls).toHaveLength(0);
    });
});

describe("loopOpenSession with an open session", () => {
    test("status without a loop says so and stores null", async () => {
        mockFetch(() => jsonResponse({ loop: null }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await loopOpenSession("status")).toBe("No loop in this session.");
        expect(useLoopStore.getState().bySession["s1"]).toBeNull();
    });

    test("status with a loop shows it and stores it", async () => {
        const loop = loopFixture();
        mockFetch(() => jsonResponse({ loop }));
        useChatStore.setState({ sessionId: "s1" });

        const text = await loopOpenSession("status");
        expect(text).toContain("fixed 5m");
        expect(useLoopStore.getState().bySession["s1"]).toEqual(loop);
    });

    test("bare loop sets a self-paced default-task loop", async () => {
        mockFetch(() =>
            jsonResponse({
                loop: loopFixture({ mode: "selfpace", interval_seconds: null }),
            }),
        );
        useChatStore.setState({ sessionId: "s1" });

        expect(await loopOpenSession("")).toBe("Loop self-paced · starting");
        expect(bodies()[0]).toMatchObject({
            action: "set",
            prompt: "",
            interval_seconds: null,
            times_limit: null,
        });
    });

    test("interval-only loop sets a fixed default-task loop", async () => {
        mockFetch(() => jsonResponse({ loop: loopFixture() }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await loopOpenSession("5m")).toBe("Loop 5m · starting");
        expect(bodies()[0]).toMatchObject({
            action: "set",
            prompt: "",
            interval_seconds: 300,
            times_limit: null,
        });
    });

    test("set posts the parsed payload and reports the armed interval", async () => {
        const loop = loopFixture();
        mockFetch(() => jsonResponse({ loop }));
        useChatStore.setState({ sessionId: "s1" });

        expect(await loopOpenSession("5m poll CI --times 10")).toBe(
            "Loop 5m · starting",
        );
        expect(bodies()[0]).toMatchObject({
            action: "set",
            prompt: "poll CI",
            interval_seconds: 300,
            times_limit: 10,
        });
        expect(useLoopStore.getState().bySession["s1"]).toEqual(loop);
    });

    test("a self-paced set reports self-paced", async () => {
        mockFetch(() =>
            jsonResponse({
                loop: loopFixture({ mode: "selfpace", interval_seconds: null }),
            }),
        );
        useChatStore.setState({ sessionId: "s1" });

        expect(await loopOpenSession("poll CI")).toBe(
            "Loop self-paced · starting",
        );
    });

    test("pause, resume and stop post their action and update the store", async () => {
        mockFetch((_call) =>
            jsonResponse({ loop: loopFixture({ status: "paused" }) }),
        );
        useChatStore.setState({ sessionId: "s1" });

        const paused = await loopOpenSession("pause");
        expect(paused).toContain("Loop paused");
        expect(useLoopStore.getState().bySession["s1"]?.status).toBe("paused");

        mockFetch(() => jsonResponse({ loop: null }));
        expect(await loopOpenSession("stop")).toBe("Loop stopped");
        expect(useLoopStore.getState().bySession["s1"]).toBeNull();
        expect(bodies().map((body) => body.action)).toContain("stop");
    });

    test("a backend refusal throws the detail for the toast", async () => {
        mockFetch(() =>
            jsonResponse({ detail: "interval must be at least 30 seconds" }, 400),
        );
        useChatStore.setState({ sessionId: "s1" });

        await expect(loopOpenSession("5s poll CI")).rejects.toThrow(
            "interval must be at least 30 seconds",
        );
    });

    test("an invalid flag throws usage before any fetch", async () => {
        mockFetch(() => jsonResponse({ loop: loopFixture() }));
        useChatStore.setState({ sessionId: "s1" });
        // Mounted subscribers from other test files may read on the session
        // change; settle those, then count only what this call adds.
        await new Promise((resolve) => setTimeout(resolve, 10));
        const before = calls.length;

        await expect(loopOpenSession("5m --until-cmd")).rejects.toThrow(
            LOOP_USAGE,
        );
        expect(calls).toHaveLength(before);
    });
});
