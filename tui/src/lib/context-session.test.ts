import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { COMMANDS, resolveCommandId } from "../commands.ts";
import { dispatchCommand } from "../commands/dispatch.ts";
import type { NovaSessionContext } from "../api/nova-api.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { contextOpenSession, formatContext } from "./context-session.ts";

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

function contextCalls(): Call[] {
    return calls.filter((call) => call.url.includes("/context"));
}

function fixture(overrides: Partial<NovaSessionContext> = {}): NovaSessionContext {
    return {
        used: 85_000,
        limit: 100_000,
        percent: 85,
        message_count: 9,
        prompt_tokens: 50_000,
        cached_tokens: 20_000,
        hit_rate: 40,
        provider: "openai",
        model: "gpt-x",
        window_limit: 200_000,
        distance_to_compaction_tokens: 15_000,
        breakdown: {
            messages_tokens: 80_000,
            prompt_overhead_tokens: 5_000,
            by_role: {
                user: { count: 2, tokens: 1_000 },
                assistant: { count: 3, tokens: 30_000 },
                tool: { count: 4, tokens: 20_000 },
            },
            image_messages: 2,
        },
        ...overrides,
    };
}

beforeEach(() => {
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useToastStore.getState().hide();
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    useToastStore.getState().hide();
});

describe("formatContext", () => {
    test("shows usage, distance, sorted breakdown, cache and the near-limit hint", () => {
        expect(formatContext(fixture())).toBe(
            [
                "Context 85k / 100k (85%) · gpt-x",
                "~15k tokens until auto-compact",
                "messages 80k · system/tools/memory overhead 5k · images: 2",
                "  assistant: 3 msgs · 30k",
                "  tool: 4 msgs · 20k",
                "  user: 2 msgs · 1k",
                "cache hit 40% (20k/50k)",
                "Near limit — run /compact soon",
            ].join("\n"),
        );
    });

    test("degrades to the first line when optional fields are absent", () => {
        const minimal: NovaSessionContext = {
            used: 999,
            limit: 1_500,
            percent: 20,
            message_count: 3,
        };
        expect(formatContext(minimal)).toBe("Context 999 / 1.5k (20%)");
    });

    test("omits the model suffix when the model is missing", () => {
        const line = formatContext(
            fixture({ model: undefined, percent: 10 }),
        ).split("\n")[0];
        expect(line).toBe("Context 85k / 100k (10%)");
    });

    test("omits the cache line when hit_rate is null", () => {
        expect(formatContext(fixture({ hit_rate: null }))).not.toContain(
            "cache hit",
        );
    });

    test("omits the images segment when there are no image messages", () => {
        const text = formatContext(
            fixture({
                breakdown: {
                    messages_tokens: 80_000,
                    prompt_overhead_tokens: 5_000,
                    image_messages: 0,
                },
            }),
        );
        expect(text).not.toContain("images:");
        expect(text).toContain(
            "messages 80k · system/tools/memory overhead 5k",
        );
    });

    test("suggests /compact at 50% and urges it at 80%", () => {
        const base = { used: 0, limit: 100, message_count: 0 };
        expect(formatContext({ ...base, percent: 49 })).not.toContain(
            "/compact",
        );
        expect(formatContext({ ...base, percent: 50 })).toContain(
            "Over half full — /compact when ready",
        );
        expect(formatContext({ ...base, percent: 79 })).toContain(
            "Over half full — /compact when ready",
        );
        expect(formatContext({ ...base, percent: 80 })).toContain(
            "Near limit — run /compact soon",
        );
    });

    test("formats token counts at the k boundaries", () => {
        const firstLine = (used: number) =>
            formatContext({ used, limit: 0, percent: 0, message_count: 0 })
                .split("\n")[0];
        expect(firstLine(999)).toBe("Context 999 / 0 (0%)");
        expect(firstLine(1_000)).toBe("Context 1k / 0 (0%)");
        expect(firstLine(1_500)).toBe("Context 1.5k / 0 (0%)");
    });
});

describe("contextOpenSession", () => {
    test("without a session it explains itself and makes no request", async () => {
        mockFetch(() => jsonResponse(fixture()));

        expect(await contextOpenSession()).toBe(
            "Nothing to show: no open session",
        );
        expect(contextCalls()).toHaveLength(0);
    });

    test("with a session it fetches and formats its context", async () => {
        mockFetch(() => jsonResponse(fixture()));
        useChatStore.setState({ sessionId: "s1" });

        const text = await contextOpenSession();

        expect(text.split("\n")[0]).toBe("Context 85k / 100k (85%) · gpt-x");
        // Mounted components from earlier files may fire their own context
        // read on the session change, so assert ours happened, not the count.
        expect(contextCalls().length).toBeGreaterThanOrEqual(1);
        expect(
            contextCalls().some((call) =>
                call.url.endsWith("/api/sessions/s1/context"),
            ),
        ).toBe(true);
    });

    test("a backend refusal propagates for the toast", async () => {
        mockFetch(() => jsonResponse({ detail: "no such session" }, 404));
        useChatStore.setState({ sessionId: "s1" });

        await expect(contextOpenSession()).rejects.toThrow("no such session");
    });
});

describe("context command", () => {
    test("is listed in the command table and resolves by id", () => {
        expect(COMMANDS.find((cmd) => cmd.id === "context")).toEqual({
            id: "context",
            label: "Context",
            description: "Show context usage and its breakdown",
            usage: "/context",
            aliases: [],
        });
        expect(resolveCommandId("context")).toBe("context");
    });

    test("dispatch shows the formatted context as a toast", async () => {
        mockFetch(() => jsonResponse(fixture()));
        useChatStore.setState({ sessionId: "s1" });

        dispatchCommand("context", "", { onExit: () => {} });
        await new Promise((resolve) => setTimeout(resolve, 0));
        await new Promise((resolve) => setTimeout(resolve, 0));

        expect(useToastStore.getState().message).toContain(
            "Context 85k / 100k (85%) · gpt-x",
        );
    });
});
