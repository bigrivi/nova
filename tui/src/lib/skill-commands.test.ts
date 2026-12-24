import {
    afterEach,
    beforeEach,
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
    parseCommand,
    resolveCommandId,
} from "../commands.ts";
import { useToastStore } from "../stores/toast-store.ts";
import {
    findMenuSkill,
    loadMenuSkills,
    refreshMenuSkills,
} from "./skill-commands.ts";
import { refreshCustomCommands } from "./custom-commands.ts";

// Same chat-stream stub pattern as custom-commands.test.ts: capture the real
// functions first so later test files keep working, then stub the send entry
// and dynamically import dispatch.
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

function writeSkill(root: string, rel: string, body: string): void {
    const path = join(root, ".nova", "skills", rel);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, body, "utf-8");
}

function writeUserSkill(novaHome: string, rel: string, body: string): void {
    const path = join(novaHome, "skills", rel);
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, body, "utf-8");
}

beforeEach(() => {
    sentMessages.length = 0;
});

afterEach(() => {
    if (ORIGINAL_NOVA_HOME === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = ORIGINAL_NOVA_HOME;
    }
    refreshMenuSkills();
    refreshCustomCommands();
});

describe("loadMenuSkills discovery", () => {
    test("finds directory and flat skills, parses frontmatter, falls back to first body line", () => {
        const workspace = makeRoot("nova-skill-ws-");
        const home = makeRoot("nova-skill-home-");
        writeSkill(
            workspace,
            join("review", "SKILL.md"),
            "---\nname: \"Code Review\"\ndescription: 'Reviews diffs'\n---\n\nReview body $1\n",
        );
        writeSkill(home, "flat.md", "# Flat title\n\nRest of flat\n");

        const skills = loadMenuSkills({
            workspaceDir: workspace,
            homeDir: home,
        });
        expect(skills.map((s) => s.id).sort()).toEqual(["flat", "review"]);
        const review = skills.find((s) => s.id === "review");
        expect(review?.name).toBe("Code Review");
        expect(review?.description).toBe("Reviews diffs");
        expect(review?.body).toBe("Review body $1\n");
        const flat = skills.find((s) => s.id === "flat");
        expect(flat?.name).toBe("flat");
        expect(flat?.description).toBe("Flat title");
        expect(flat?.body).toContain("Rest of flat");
    });

    test("project wins over user for the same id", () => {
        const workspace = makeRoot("nova-skill-ws-");
        const home = makeRoot("nova-skill-home-");
        writeSkill(workspace, join("shared", "SKILL.md"), "project body");
        writeSkill(home, "shared.md", "user body");

        const [skill] = loadMenuSkills({
            workspaceDir: workspace,
            homeDir: home,
        });
        expect(skill?.body).toBe("project body");
    });

    test("truncates bodies over 25000 bytes", () => {
        const workspace = makeRoot("nova-skill-ws-");
        writeSkill(workspace, "big.md", "a".repeat(30000));

        const [skill] = loadMenuSkills({
            workspaceDir: workspace,
            homeDir: join(makeRoot("nova-skill-home-"), "absent"),
        });
        expect(skill?.body.length).toBe(25000);
    });

    test("skips broken, dot, and skill-less entries", () => {
        const workspace = makeRoot("nova-skill-ws-");
        writeSkill(workspace, "good.md", "good body");
        writeSkill(workspace, ".hidden.md", "hidden");
        writeSkill(workspace, join("empty-dir", "notes.txt"), "no skill");
        const broken = join(workspace, ".nova", "skills", "broken.md");
        symlinkSync(join(workspace, "does-not-exist.md"), broken);

        const skills = loadMenuSkills({
            workspaceDir: workspace,
            homeDir: join(makeRoot("nova-skill-home-"), "absent"),
        });
        expect(skills.map((s) => s.id)).toEqual(["good"]);
    });

    test("missing directories yield an empty list", () => {
        const skills = loadMenuSkills({
            workspaceDir: join(makeRoot("nova-skill-ws-"), "absent"),
            homeDir: join(makeRoot("nova-skill-home-"), "absent"),
        });
        expect(skills).toEqual([]);
    });
});

describe("skill menu and resolve integration", () => {
    function installSkills(files: Record<string, string>): void {
        const novaHome = makeRoot("nova-skill-home-");
        for (const [rel, body] of Object.entries(files)) {
            writeUserSkill(novaHome, rel, body);
        }
        process.env.NOVA_HOME = novaHome;
        refreshMenuSkills();
        refreshCustomCommands();
    }

    test("unshadowed skills appear as /<id> and resolve to skill:<id>", () => {
        installSkills({
            [join("summarize", "SKILL.md")]:
                "---\ndescription: Summarize text\n---\nSummarize: $ARGUMENTS",
            "plain.md": "Plain body",
        });
        expect(resolveCommandId("summarize")).toBe("skill:summarize");
        expect(resolveCommandId("skill:summarize")).toBe("skill:summarize");
        expect(resolveCommandId("SKILL:SUMMARIZE")).toBe("skill:summarize");
        expect(findMenuSkill("Summarize")?.id).toBe("summarize");
        const found = matchCommands("/summ");
        expect(found.find((c) => c.id === "summarize")).toMatchObject({
            id: "summarize",
            usage: "/summarize",
            description: "Summarize text [skill]",
            aliases: [],
        });
        expect(parseCommand("/skill:summarize some text")).toEqual({
            id: "skill:summarize",
            args: "some text",
            rawArgs: "some text",
        });
    });

    test("builtin-shadowed skills use /skill:<id> and say shadowed", () => {
        installSkills({
            [join("help", "SKILL.md")]:
                "---\ndescription: Help skill\n---\nSkill help body",
        });
        expect(resolveCommandId("help")).toBe("help");
        expect(resolveCommandId("skill:help")).toBe("skill:help");
        const found = matchCommands("/skill:he");
        expect(found.find((c) => c.id === "skill:help")).toMatchObject({
            id: "skill:help",
            usage: "/skill:help",
            description: "Help skill [skill · shadowed]",
        });
    });

    test("custom-shadowed skills use /skill:<id> and plain resolve goes to custom", () => {
        installSkills({
            [join("deploy", "SKILL.md")]:
                "---\ndescription: Deploy skill\n---\nSKILL $1",
        });
        const novaHome = process.env.NOVA_HOME ?? "";
        const cmdPath = join(novaHome, "commands", "deploy.md");
        mkdirSync(dirname(cmdPath), { recursive: true });
        writeFileSync(cmdPath, "CUSTOM $1", "utf-8");
        refreshCustomCommands();

        expect(resolveCommandId("deploy")).toBe("deploy");
        expect(resolveCommandId("skill:deploy")).toBe("skill:deploy");
        const found = matchCommands("/skill:dep");
        expect(found.find((c) => c.id === "skill:deploy")).toMatchObject({
            id: "skill:deploy",
            usage: "/skill:deploy",
            description: "Deploy skill [skill · shadowed]",
        });
        expect(
            matchCommands("/dep").some((c) => c.id === "skill:deploy"),
        ).toBe(true);
    });

    test("unknown skills resolve to null", () => {
        installSkills({ "known.md": "Known body" });
        expect(resolveCommandId("skill:nope")).toBeNull();
        expect(resolveCommandId("nope-xyz")).toBeNull();
    });

    test("dispatch expands skill placeholders and sends as a chat turn", () => {
        installSkills({
            [join("echo-skill", "SKILL.md")]: "Echo: $1 / $ARGUMENTS",
        });
        useToastStore.getState().hide();

        dispatchCommand(
            "echo-skill",
            'a "b c"',
            { onExit: () => {} },
            'a "b c"',
        );
        expect(sentMessages).toEqual(['Echo: a / a "b c"']);

        sentMessages.length = 0;
        dispatchCommand(
            "skill:echo-skill",
            "x y",
            { onExit: () => {} },
            "x y",
        );
        expect(sentMessages).toEqual(["Echo: x / x y"]);
    });

    test("dispatch appends Arguments when no placeholder was replaced", () => {
        installSkills({ "plain-skill.md": "Do the thing." });

        dispatchCommand(
            "plain-skill",
            "extra stuff",
            { onExit: () => {} },
            "extra stuff",
        );
        expect(sentMessages).toEqual([
            "Do the thing.\n\nArguments: extra stuff",
        ]);

        sentMessages.length = 0;
        dispatchCommand("plain-skill", "", { onExit: () => {} }, "");
        expect(sentMessages).toEqual(["Do the thing."]);
    });

    test("plain id dispatch goes to custom, skill:<id> forces the skill", () => {
        installSkills({
            [join("deploy", "SKILL.md")]: "SKILL $1",
        });
        const novaHome = process.env.NOVA_HOME ?? "";
        const cmdPath = join(novaHome, "commands", "deploy.md");
        mkdirSync(dirname(cmdPath), { recursive: true });
        writeFileSync(cmdPath, "CUSTOM $1", "utf-8");
        refreshCustomCommands();

        dispatchCommand("deploy", "prod", { onExit: () => {} }, "prod");
        expect(sentMessages).toEqual(["CUSTOM prod"]);

        sentMessages.length = 0;
        dispatchCommand(
            "skill:deploy",
            "prod",
            { onExit: () => {} },
            "prod",
        );
        expect(sentMessages).toEqual(["SKILL prod"]);
    });

    test("unknown skills keep the unknown-command toast", () => {
        installSkills({ "known.md": "Known body" });
        useToastStore.getState().hide();

        dispatchCommand("skill:nope", "", { onExit: () => {} }, "");
        expect(sentMessages).toEqual([]);
        expect(useToastStore.getState().message ?? "").toContain(
            "Unknown command /skill:nope",
        );

        useToastStore.getState().hide();
        dispatchCommand("nope-xyz", "", { onExit: () => {} }, "");
        expect(sentMessages).toEqual([]);
        expect(useToastStore.getState().message ?? "").toContain(
            "Unknown command /nope-xyz",
        );
    });
});
