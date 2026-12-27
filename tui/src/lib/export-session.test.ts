import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { COMMANDS, resolveCommandId } from "../commands.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import {
    exportOpenSession,
    parseExportArgs,
    slugifySessionTitle,
} from "./export-session.ts";

type Call = { url: string; init?: RequestInit };

const originalFetch = globalThis.fetch;
let calls: Call[] = [];
let workspaceDir = "";

function mockFetch(handler: (call: Call) => Response): void {
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
        const call = { url: String(input), init };
        calls.push(call);
        return Promise.resolve(handler(call));
    }) as typeof fetch;
}

function textResponse(
    body: string,
    headers: Record<string, string> = {},
    status = 200,
): Response {
    return new Response(body, { status, headers });
}

beforeEach(() => {
    useTabStore.getState().reset();
    useChatStore.getState().reset();
    useChatStore.setState({ sessionId: null });
    workspaceDir = mkdtempSync(join(tmpdir(), "nova-export-test-"));
    calls = [];
});

afterEach(() => {
    globalThis.fetch = originalFetch;
    calls = [];
    useTabStore.getState().reset();
    useChatStore.getState().reset();
});

describe("parseExportArgs", () => {
    test("no args defaults to markdown without a path", () => {
        expect(parseExportArgs("")).toEqual({ format: "md", path: undefined });
        expect(parseExportArgs("  ")).toEqual({
            format: "md",
            path: undefined,
        });
    });

    test("a leading md/jsonl token is the format", () => {
        expect(parseExportArgs("jsonl")).toEqual({
            format: "jsonl",
            path: undefined,
        });
        expect(parseExportArgs("MD")).toEqual({
            format: "md",
            path: undefined,
        });
    });

    test("a lone non-format token is the path, format stays markdown", () => {
        expect(parseExportArgs("notes/out.md")).toEqual({
            format: "md",
            path: "notes/out.md",
        });
    });

    test("format followed by path keeps both", () => {
        expect(parseExportArgs("jsonl sub folder/out.jsonl")).toEqual({
            format: "jsonl",
            path: "sub folder/out.jsonl",
        });
    });
});

describe("slugifySessionTitle", () => {
    test("lowercases, hyphenates and truncates to 40 chars", () => {
        expect(slugifySessionTitle("My Chat! (draft)", "ses_123456789")).toBe(
            "my-chat-draft",
        );
        expect(slugifySessionTitle("a".repeat(60), "s1")).toBe("a".repeat(40));
    });

    test("falls back to the short session id", () => {
        expect(slugifySessionTitle(null, "ses_123456789")).toBe("ses_1234");
        expect(slugifySessionTitle("!!!", "ses_123456789")).toBe("ses_1234");
        expect(slugifySessionTitle("中文标题", "ses_123456789")).toBe("ses_1234");
    });
});

describe("export command table", () => {
    test("registers /export", () => {
        expect(COMMANDS.some((cmd) => cmd.id === "export")).toBe(true);
        expect(resolveCommandId("export")).toBe("export");
    });
});

describe("exportOpenSession", () => {
    test("no open session hints without a request", async () => {
        mockFetch(() => textResponse("# hi"));
        expect(await exportOpenSession("", workspaceDir)).toBe(
            "Nothing to export: no open session",
        );
        expect(calls).toHaveLength(0);
    });

    test("writes the server-named file into the workspace root", async () => {
        mockFetch(() =>
            textResponse("# My Chat\n\nhello\n", {
                "Content-Disposition": 'attachment; filename="my-chat.md"',
            }),
        );
        useChatStore.setState({ sessionId: "ses_123456789" });

        const message = await exportOpenSession("", workspaceDir);

        expect(calls[0]?.url).toEndWith(
            "/api/sessions/ses_123456789/export?format=md",
        );
        expect(message).toBe(
            `Exported session to ${join(workspaceDir, "my-chat.md")}`,
        );
        expect(readFileSync(join(workspaceDir, "my-chat.md"), "utf-8")).toBe(
            "# My Chat\n\nhello\n",
        );
    });

    test("without a server filename the tab title slug names the file", async () => {
        mockFetch(() => textResponse("[]\n"));
        useChatStore.setState({ sessionId: "ses_123456789" });
        useTabStore.getState().create({
            sessionId: "ses_123456789",
            title: "Deep Research Session",
        });

        await exportOpenSession("jsonl", workspaceDir);

        expect(calls[0]?.url).toEndWith("?format=jsonl");
        expect(
            readFileSync(join(workspaceDir, "deep-research-session.jsonl"), "utf-8"),
        ).toBe("[]\n");
    });

    test("an explicit relative path resolves inside the workspace", async () => {
        mockFetch(() => textResponse("# hi\n"));
        useChatStore.setState({ sessionId: "s1" });

        const message = await exportOpenSession(
            "md notes/today.md",
            workspaceDir,
        );

        const target = join(workspaceDir, "notes/today.md");
        expect(message).toBe(`Exported session to ${target}`);
        expect(readFileSync(target, "utf-8")).toBe("# hi\n");
    });

    test("an absolute path is used as given", async () => {
        mockFetch(() => textResponse("# hi\n"));
        useChatStore.setState({ sessionId: "s1" });
        const target = join(workspaceDir, "elsewhere.md");

        await exportOpenSession(target, workspaceDir);

        expect(readFileSync(target, "utf-8")).toBe("# hi\n");
    });

    test("a backend refusal throws to the toast", async () => {
        mockFetch(() =>
            textResponse(
                JSON.stringify({ detail: "Session 's1' not found" }),
                { "Content-Type": "application/json" },
                404,
            ),
        );
        useChatStore.setState({ sessionId: "s1" });

        await expect(exportOpenSession("", workspaceDir)).rejects.toThrow(
            "not found",
        );
    });
});
