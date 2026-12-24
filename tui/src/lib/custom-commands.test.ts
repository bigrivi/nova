import {
    afterEach,
    describe,
    expect,
    mock,
    test,
} from "bun:test";
import {
    mkdirSync,
    mkdtempSync,
    symlinkSync,
    writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import {
    matchCommands,
    resolveCommandId,
} from "../commands.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    describeCustomCommand,
    expandCustomCommand,
    loadCustomCommands,
    refreshCustomCommands,
    splitCommandArgs,
} from "./custom-commands.ts";

// Composer tests stub chat-stream process-wide via mock.module, so stub the
// send entry here and dynamically import dispatch after registering it (the
// same pattern those files use for Composer). Capture the real functions
// first: every other export delegates to them so later test files keep
// working, and runChatStream delegates only once a later file arms the
// stream transport via setStreamTransportForTest.
const realChatStream = await import("../stream/chat-stream.ts");
const {
    runChatStream: realRunChatStream,
    submitGoalTurn: realSubmitGoalTurn,
    regenerateLastAnswer: realRegenerateLastAnswer,
    editAndResend: realEditAndResend,
    enqueueChatStream: realEnqueueChatStream,
    resumeChatStream: realResumeChatStream,
    submitAskAnswers: realSubmitAskAnswers,
    submitAskCancel: realSubmitAskCancel,
    formatAskAnswers: realFormatAskAnswers,
    consumeOwnActive: realConsumeOwnActive,
    parkTail: realParkTail,
    abortTabStream: realAbortTabStream,
    hasTabStream: realHasTabStream,
    setInterruptTransportForTest: realSetInterruptTransportForTest,
    resetInterruptGuardForTest: realResetInterruptGuardForTest,
    setStreamTransportForTest: realSetStreamTransportForTest,
    requestInterrupt: realRequestInterrupt,
} = realChatStream;
const sentMessages: string[] = [];
let transportArmed = false;
mock.module("../stream/chat-stream.ts", () => ({
    runChatStream: async (
        options: Parameters<typeof realRunChatStream>[0],
    ) => {
        sentMessages.push(options.message);
        if (transportArmed) await realRunChatStream(options);
    },
    submitGoalTurn: (message: string) => realSubmitGoalTurn(message),
    regenerateLastAnswer: () => realRegenerateLastAnswer(),
    editAndResend: (messageId: string, text: string) =>
        realEditAndResend(messageId, text),
    enqueueChatStream: (
        options: Parameters<typeof realEnqueueChatStream>[0],
    ) => realEnqueueChatStream(options),
    resumeChatStream: (sessionId: string) =>
        realResumeChatStream(sessionId),
    submitAskAnswers: (
        questions: Parameters<typeof realSubmitAskAnswers>[0],
        answers: Record<string, string>,
    ) => realSubmitAskAnswers(questions, answers),
    submitAskCancel: (
        questions: Parameters<typeof realSubmitAskCancel>[0],
    ) => realSubmitAskCancel(questions),
    formatAskAnswers: (
        questions: Parameters<typeof realFormatAskAnswers>[0],
        answers: Record<string, string>,
    ) => realFormatAskAnswers(questions, answers),
    consumeOwnActive: (sessionId: string) =>
        realConsumeOwnActive(sessionId),
    parkTail: (sessionId: string) => realParkTail(sessionId),
    abortTabStream: (tabId: string) => realAbortTabStream(tabId),
    hasTabStream: (tabId: string) => realHasTabStream(tabId),
    setInterruptTransportForTest: (
        transport: Parameters<typeof realSetInterruptTransportForTest>[0],
    ) => realSetInterruptTransportForTest(transport),
    resetInterruptGuardForTest: () => realResetInterruptGuardForTest(),
    setStreamTransportForTest: (
        transport: Parameters<typeof realSetStreamTransportForTest>[0],
    ) => {
        transportArmed = transport !== null && transport !== undefined;
        realSetStreamTransportForTest(transport);
    },
    requestInterrupt: () => realRequestInterrupt(),
}));
const { dispatchCommand } = await import("../commands/dispatch.ts");

const ORIGINAL_NOVA_HOME = process.env.NOVA_HOME;

function makeRoot(prefix: string): string {
    return mkdtempSync(join(tmpdir(), prefix));
}

function writeCommand(root: string, rel: string, body: string): void {
    const path = join(root, ".nova", "commands", rel);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, body, "utf-8");
}

afterEach(() => {
    if (ORIGINAL_NOVA_HOME === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = ORIGINAL_NOVA_HOME;
    }
    refreshCustomCommands();
});

describe("loadCustomCommands discovery", () => {
    test("finds project and user commands recursively, skipping non-md and dotfiles", () => {
        const workspace = makeRoot("nova-custom-ws-");
        const home = makeRoot("nova-custom-home-");
        writeCommand(workspace, "alpha.md", "Alpha body");
        writeCommand(workspace, "nested/deep.md", "Deep body");
        writeCommand(workspace, "notes.txt", "not a command");
        writeCommand(workspace, ".hidden.md", "hidden");
        writeCommand(workspace, ".secrets/inner.md", "hidden dir");
        writeCommand(home, "beta.md", "Beta body");

        const commands = loadCustomCommands({
            workspaceDir: workspace,
            homeDir: home,
        });
        expect(commands.map((c) => c.name).sort()).toEqual([
            "alpha",
            "beta",
            "deep",
        ]);
        expect(commands.find((c) => c.name === "alpha")?.scope).toBe(
            "project",
        );
        expect(commands.find((c) => c.name === "beta")?.scope).toBe("user");
    });

    test("project wins over user for the same name", () => {
        const workspace = makeRoot("nova-custom-ws-");
        const home = makeRoot("nova-custom-home-");
        writeCommand(workspace, "shared.md", "project version");
        writeCommand(home, "shared.md", "user version");

        const [cmd] = loadCustomCommands({
            workspaceDir: workspace,
            homeDir: home,
        });
        expect(cmd?.body).toBe("project version");
        expect(cmd?.scope).toBe("project");
    });

    test("same-scope collision takes the first file by relative path", () => {
        const workspace = makeRoot("nova-custom-ws-");
        writeCommand(workspace, "z-dir/dup.md", "z version");
        writeCommand(workspace, "a-dir/dup.md", "a version");

        const commands = loadCustomCommands({ workspaceDir: workspace });
        expect(commands).toHaveLength(1);
        expect(commands[0]?.body).toBe("a version");
    });

    test("truncates bodies over 25000 bytes", () => {
        const workspace = makeRoot("nova-custom-ws-");
        writeCommand(workspace, "big.md", "a".repeat(30000));

        const [cmd] = loadCustomCommands({ workspaceDir: workspace });
        expect(cmd?.body.length).toBe(25000);
    });

    test("missing directories yield an empty list", () => {
        const commands = loadCustomCommands({
            workspaceDir: join(makeRoot("nova-custom-ws-"), "absent"),
            homeDir: join(makeRoot("nova-custom-home-"), "absent"),
        });
        expect(commands).toEqual([]);
    });

    test("an unreadable file is skipped without failing the load", () => {
        const workspace = makeRoot("nova-custom-ws-");
        writeCommand(workspace, "good.md", "good body");
        const broken = join(
            workspace,
            ".nova",
            "commands",
            "broken.md",
        );
        symlinkSync(join(workspace, "does-not-exist.md"), broken);

        const commands = loadCustomCommands({ workspaceDir: workspace });
        expect(commands.map((c) => c.name)).toEqual(["good"]);
    });

    test("results are cached until refreshCustomCommands", () => {
        const workspace = makeRoot("nova-custom-ws-");
        writeCommand(workspace, "first.md", "first");

        expect(
            loadCustomCommands({ workspaceDir: workspace }),
        ).toHaveLength(1);
        writeCommand(workspace, "second.md", "second");
        expect(
            loadCustomCommands({ workspaceDir: workspace }),
        ).toHaveLength(1);

        refreshCustomCommands();
        expect(
            loadCustomCommands({ workspaceDir: workspace }),
        ).toHaveLength(2);
    });
});

describe("describeCustomCommand", () => {
    test("skips YAML frontmatter and strips heading markers", () => {
        const body = "---\nname: x\ndescription: from fm\n---\n\n# **Deploy** `prod`\nrest";
        expect(describeCustomCommand(body)).toBe("Deploy prod");
    });

    test("collapses whitespace and truncates to 80 characters", () => {
        const line = `word  ${"x".repeat(100)}`;
        const described = describeCustomCommand(line);
        expect(described.length).toBe(80);
        expect(described).not.toContain("  ");
    });

    test("returns empty string when no usable line exists", () => {
        expect(describeCustomCommand("")).toBe("");
        expect(describeCustomCommand("---\nonly: fm\n---\n")).toBe("");
        expect(describeCustomCommand("---\nunclosed")).toBe("");
    });
});

describe("splitCommandArgs", () => {
    test("groups single- and double-quoted spans and drops the quotes", () => {
        expect(splitCommandArgs(`a "b c" d 'e f'`)).toEqual([
            "a",
            "b c",
            "d",
            "e f",
        ]);
    });

    test("tolerates unterminated quotes and keeps empty quoted args", () => {
        expect(splitCommandArgs(`a "b c`)).toEqual(["a", "b c"]);
        expect(splitCommandArgs(`a "" b`)).toEqual(["a", "", "b"]);
    });
});

describe("expandCustomCommand", () => {
    test("expands $ARGUMENTS, $@ and ${@} to the raw argument string", () => {
        expect(expandCustomCommand("[$ARGUMENTS]", 'a "b c"')).toBe(
            '[a "b c"]',
        );
        expect(expandCustomCommand("[$@]", "x  y")).toBe("[x  y]");
        expect(expandCustomCommand("[${@}]", " x ")).toBe("[x]");
        expect(expandCustomCommand("[${ARGUMENTS}]", "x")).toBe("[x]");
    });

    test("expands positional params, multi-digit first", () => {
        const raw = "a1 a2 a3 a4 a5 a6 a7 a8 a9 a10";
        expect(expandCustomCommand("$10/$1/${10}/${2}", raw)).toBe(
            "a10/a1/a10/a2",
        );
        expect(expandCustomCommand("[$3]", "only")).toBe("[]");
    });

    test("positional params come from quote-aware splitting", () => {
        expect(expandCustomCommand("$1|$2|$3", `a "b c" d`)).toBe(
            "a|b c|d",
        );
    });

    test("applies positional defaults for missing or empty params", () => {
        expect(expandCustomCommand("${2:-d}", "x y")).toBe("y");
        expect(expandCustomCommand("${2:-d}", "x")).toBe("d");
        expect(expandCustomCommand("${2:-d}", `x ""`)).toBe("d");
    });

    test("applies the $@ default only when there are no params", () => {
        expect(expandCustomCommand("${@:-d}", "")).toBe("d");
        expect(expandCustomCommand("${@:-d}", "x y")).toBe("x y");
    });

    test("slices positional params with ${@:N} and ${@:N:L}", () => {
        expect(expandCustomCommand("${@:2}", "a b c")).toBe("b c");
        expect(expandCustomCommand("${@:2:1}", "a b c")).toBe("b");
        expect(expandCustomCommand("[${@:99}]", "a b")).toBe("[]");
        expect(expandCustomCommand("[${@:2:99}]", "a b")).toBe("[b]");
    });

    test("leaves unknown braced forms untouched", () => {
        expect(expandCustomCommand("${HOME} $1", "x")).toBe("${HOME} x");
    });

    test("does not rescan expanded parameter text", () => {
        expect(expandCustomCommand("$ARGUMENTS", "$1 hello")).toBe(
            "$1 hello",
        );
        expect(expandCustomCommand("$1", "$2")).toBe("$2");
    });
});

describe("custom command integration", () => {
    function installUserCommands(files: Record<string, string>): void {
        const novaHome = makeRoot("nova-custom-home-");
        for (const [rel, body] of Object.entries(files)) {
            const path = join(novaHome, "commands", rel);
            mkdirSync(dirname(path), { recursive: true });
            writeFileSync(path, body, "utf-8");
        }
        process.env.NOVA_HOME = novaHome;
        refreshCustomCommands();
    }

    test("builtin wins over a same-named custom command", () => {
        installUserCommands({
            "help.md": "custom help body",
        });
        expect(resolveCommandId("help")).toBe("help");
        const ids = matchCommands("/help").map((c) => c.id);
        expect(ids.filter((id) => id === "help")).toHaveLength(1);
    });

    test("non-colliding custom commands resolve and appear in the menu", () => {
        installUserCommands({
            "greet.md": "# Greet someone\n\nSay hello to $1",
        });
        expect(resolveCommandId("greet")).toBe("greet");
        expect(resolveCommandId("GREET")).toBe("greet");
        const found = matchCommands("/gre");
        expect(found.map((c) => c.id)).toContain("greet");
        expect(found.find((c) => c.id === "greet")).toMatchObject({
            id: "greet",
            label: "greet",
            description: "Greet someone",
            usage: "/greet",
            aliases: [],
        });
    });

    test("dispatch expands a custom command and sends it as a chat turn", () => {
        installUserCommands({
            "greet.md": "Hello $1, all: $ARGUMENTS",
        });
        useToastStore.getState().hide();

        dispatchCommand(
            "greet",
            'a "b c"',
            { onExit: () => {} },
            'a "b c"',
        );
        expect(sentMessages).toEqual(['Hello a, all: a "b c"']);
        expect(useToastStore.getState().message ?? "").not.toContain(
            "Unknown command",
        );
    });
});
