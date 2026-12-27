import { describe, expect, test } from "bun:test";
import {
    COMMANDS,
    matchCommands,
    parseCommand,
    resolveCommandId,
    unknownSlashCommand,
} from "./commands.ts";

describe("rename command", () => {
    test("is listed with usage and no aliases", () => {
        expect(COMMANDS.find((cmd) => cmd.id === "rename")).toEqual({
            id: "rename",
            label: "Rename",
            description: "Rename the current session",
            usage: "/rename <name>",
            aliases: [],
        });
    });

    test("/rename My session parses to id rename with args", () => {
        expect(parseCommand("/rename My session")).toEqual({
            id: "rename",
            args: "My session",
            rawArgs: "My session",
        });
    });

    test("/ren completes to rename", () => {
        expect(matchCommands("/ren").map((cmd) => cmd.id)).toContain("rename");
    });
});

describe("pr-comments command", () => {
    test("is listed with its usage", () => {
        expect(COMMANDS.find((cmd) => cmd.id === "pr-comments")).toEqual({
            id: "pr-comments",
            label: "PR comments",
            description:
                "Show review and discussion comments on this branch's pull request",
            usage: "/pr-comments",
            aliases: [],
        });
    });
});

describe("command resolution and unknown slash input", () => {
    test("resolves ids and aliases, rejects unknown ids", () => {
        expect(resolveCommandId("quit")).toBe("quit");
        expect(resolveCommandId("q")).toBe("quit");
        expect(resolveCommandId("ls")).toBe("sessions");
        expect(resolveCommandId("nope")).toBeNull();
    });

    test("unimplemented skill commands are no longer listed", () => {
        const ids = COMMANDS.map((cmd) => cmd.id);
        expect(ids).not.toContain("install-skill");
        expect(ids).not.toContain("install-global-skill");
        expect(ids).toContain("help");
    });

    test("flags a mistyped command but leaves paths and bare slash alone", () => {
        expect(unknownSlashCommand("/wat")).toBe("wat");
        expect(unknownSlashCommand("/wat now")).toBe("wat");
        expect(unknownSlashCommand("/help")).toBeNull();
        expect(unknownSlashCommand("/q")).toBeNull();
        expect(unknownSlashCommand("/Users/me/file")).toBeNull();
        expect(unknownSlashCommand("/")).toBeNull();
        expect(unknownSlashCommand("hello")).toBeNull();
    });
});
