import { describe, expect, it } from "vitest";

import type { NovaSlashCommands } from "../types/nova";
import {
    LOOP_USAGE,
    builtinSlashEntries,
    formatGoal,
    formatLoop,
    parseBuiltinSlash,
    parseLoopSetArgs,
} from "./builtin-slash";
import { expandSlashPrompt, slashEntries } from "./slash-command";

describe("parseBuiltinSlash", () => {
    it("parses a built-in with its raw argument string untouched", () => {
        expect(parseBuiltinSlash("/goal ship the thing")).toEqual({
            command: "goal",
            args: "ship the thing",
        });
        expect(parseBuiltinSlash("/loop 5m poll CI --times 3")).toEqual({
            command: "loop",
            args: "5m poll CI --times 3",
        });
        expect(parseBuiltinSlash("/compact")).toEqual({
            command: "compact",
            args: "",
        });
        expect(parseBuiltinSlash("/btw why three attempts?")).toEqual({
            command: "btw",
            args: "why three attempts?",
        });
        expect(parseBuiltinSlash("/pr-comments")).toEqual({
            command: "pr-comments",
            args: "",
        });
        expect(parseBuiltinSlash("/pr-comments extra ignored")).toEqual({
            command: "pr-comments",
            args: "extra ignored",
        });
        expect(parseBuiltinSlash("/diff")).toEqual({
            command: "diff",
            args: "",
        });
        expect(parseBuiltinSlash("/diff src/app.ts")).toEqual({
            command: "diff",
            args: "src/app.ts",
        });
        expect(parseBuiltinSlash("  /CONTEXT  ")).toEqual({
            command: "context",
            args: "",
        });
    });

    it("returns null for skill:-prefixed, unknown and plain text", () => {
        expect(parseBuiltinSlash("/skill:goal x")).toBeNull();
        expect(parseBuiltinSlash("/nope x")).toBeNull();
        expect(parseBuiltinSlash("plain text")).toBeNull();
        expect(parseBuiltinSlash("/usr/bin")).toBeNull();
    });
});

describe("built-in priority over custom commands and skills", () => {
    const catalog: NovaSlashCommands = {
        commands: [
            {
                name: "goal",
                description: "Custom goal",
                body: "Custom $1",
                scope: "user",
            },
        ],
        skills: [
            {
                id: "goal",
                name: "Goal skill",
                description: "Skill goal",
                body: "Skill $1",
                scope: "user",
            },
        ],
    };

    it("drops a custom command colliding with a built-in and shadows the skill", () => {
        const entries = slashEntries(catalog);
        expect(entries.filter((e) => e.token === "goal")).toHaveLength(1);
        expect(entries[0]).toMatchObject({ kind: "builtin", token: "goal" });
        expect(entries.map((e) => e.token)).toContain("skill:goal");
    });

    it("lists btw in the built-in menu entries with its usage", () => {
        const entry = builtinSlashEntries().find((e) => e.token === "btw");
        expect(entry).toMatchObject({
            kind: "builtin",
            description: "/btw <question>",
        });
    });

    it("prefers the btw built-in over a custom command with the same name", () => {
        const entries = slashEntries({
            commands: [
                {
                    name: "btw",
                    description: "Custom btw",
                    body: "Custom $1",
                    scope: "user",
                },
            ],
            skills: [],
        });
        expect(entries.filter((e) => e.token === "btw")).toHaveLength(1);
        expect(entries.find((e) => e.token === "btw")).toMatchObject({
            kind: "builtin",
        });
    });

    it("lists pr-comments in the built-in menu entries with its usage", () => {
        const entry = builtinSlashEntries().find(
            (e) => e.token === "pr-comments",
        );
        expect(entry).toMatchObject({
            kind: "builtin",
            description: "/pr-comments",
        });
    });

    it("prefers the pr-comments built-in over a custom command with the same name", () => {
        const entries = slashEntries({
            commands: [
                {
                    name: "pr-comments",
                    description: "Custom pr-comments",
                    body: "Custom $1",
                    scope: "user",
                },
            ],
            skills: [],
        });
        expect(entries.filter((e) => e.token === "pr-comments")).toHaveLength(
            1,
        );
        expect(entries.find((e) => e.token === "pr-comments")).toMatchObject({
            kind: "builtin",
        });
    });

    it("lists diff in the built-in menu entries with its usage", () => {
        const entry = builtinSlashEntries().find((e) => e.token === "diff");
        expect(entry).toMatchObject({
            kind: "builtin",
            description: "/diff",
        });
    });

    it("prefers the diff built-in over a custom command with the same name", () => {
        const entries = slashEntries({
            commands: [
                {
                    name: "diff",
                    description: "Custom diff",
                    body: "Custom $1",
                    scope: "user",
                },
            ],
            skills: [],
        });
        expect(entries.filter((e) => e.token === "diff")).toHaveLength(1);
        expect(entries.find((e) => e.token === "diff")).toMatchObject({
            kind: "builtin",
        });
    });

    it("still expands a skill named like a built-in via the skill: prefix", () => {
        expect(expandSlashPrompt("/skill:goal x", catalog)).toBe("Skill x");
    });
});

describe("parseLoopSetArgs (TUI parity)", () => {
    it("splits a leading interval from the prompt", () => {
        expect(parseLoopSetArgs("5m poll CI")).toMatchObject({
            action: "set",
            interval_seconds: 300,
            prompt: "poll CI",
            times_limit: null,
        });
        expect(parseLoopSetArgs("every 2 hours poll CI")).toMatchObject({
            interval_seconds: 7200,
            prompt: "poll CI",
        });
        expect(parseLoopSetArgs("poll CI")).toMatchObject({
            interval_seconds: null,
            prompt: "poll CI",
        });
    });

    it("parses flags anywhere in the argument string", () => {
        expect(
            parseLoopSetArgs("--times 10 --later 5m poll CI --forever"),
        ).toMatchObject({
            interval_seconds: 300,
            prompt: "poll CI",
            times_limit: 10,
            later: true,
            forever: true,
        });
        expect(parseLoopSetArgs("5m poll CI --until CI is green")).toMatchObject(
            { prompt: "poll CI", until_condition: "CI is green" },
        );
        expect(
            parseLoopSetArgs("poll CI --until-cmd test -f /tmp/ok"),
        ).toMatchObject({ until_command: "test -f /tmp/ok" });
    });

    it("strips outer quotes and keeps flag-like text inside quotes", () => {
        const parsed = parseLoopSetArgs(
            '30s "check status --until now" --until-cmd "grep -q READY status.txt" --times 20',
        );
        expect(parsed).toMatchObject({
            prompt: "check status --until now",
            interval_seconds: 30,
            until_command: "grep -q READY status.txt",
            times_limit: 20,
        });
        expect(parsed.until_condition).toBeUndefined();
    });

    it("throws the usage line on malformed flags", () => {
        expect(() => parseLoopSetArgs("poll CI --times")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --times 0")).toThrow(LOOP_USAGE);
        expect(() => parseLoopSetArgs("poll CI --until")).toThrow(LOOP_USAGE);
    });
});

describe("formatGoal and formatLoop", () => {
    it("formats a goal with rounds and tokens", () => {
        expect(
            formatGoal({
                id: "g1",
                objective: "ship",
                status: "active",
                reason: "",
                rounds: 2,
                max_rounds: 10,
                stalls: 0,
                updated_at: 0,
                token_budget: 1000,
                tokens_used: 250,
                parse_failures: 0,
                transport_failures: 0,
            }),
        ).toBe("Goal active · 2/10 rounds · 250/1000 tokens");
    });

    it("formats a loop with mode, ticks and next run", () => {
        const line = formatLoop({
            id: "l1",
            session_id: "s1",
            prompt: "poll CI",
            mode: "fixed",
            interval_seconds: 300,
            ticks: 1,
            max_ticks: 0,
            times_limit: 5,
            until_condition: "",
            until_command: "",
            forever: false,
            status: "active",
            next_run_at: Date.now() + 300_000,
            last_run_at: null,
            last_status: "",
            last_error: "",
            quiet_streak: 0,
            created_at: 0,
            updated_at: 0,
            expires_at: null,
        });
        expect(line).toContain("Loop active");
        expect(line).toContain("fixed 5m");
        expect(line).toContain("1/5");
        expect(line).toContain("prompt: poll CI");
    });
});
