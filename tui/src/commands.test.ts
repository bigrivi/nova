import { describe, expect, test } from "bun:test";
import { COMMANDS, matchCommands, parseCommand } from "./commands.ts";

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
        });
    });

    test("/ren completes to rename", () => {
        expect(matchCommands("/ren").map((cmd) => cmd.id)).toContain("rename");
    });
});
