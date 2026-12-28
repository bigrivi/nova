import { describe, expect, it } from "vitest";

import type { NovaSlashCommands } from "../types/nova";
import {
    applySlashCommand,
    detectSlash,
    expandCustomCommand,
    expandSkillBody,
    expandSlashPrompt,
    filterSlashCommands,
    slashEntries,
    splitCommandArgs,
} from "./slash-command";

const catalog: NovaSlashCommands = {
    commands: [
        {
            name: "review",
            description: "Review code",
            body: "Review $ARGUMENTS against $1",
            scope: "project",
        },
    ],
    skills: [
        {
            id: "review",
            name: "Reviewer",
            description: "Skill review",
            body: "Skill body $1",
            scope: "user",
        },
        {
            id: "deep",
            name: "Deep",
            description: "Go deep",
            body: "Deep body",
            scope: "user",
        },
    ],
};

describe("detectSlash", () => {
    it("detects a slash token at the caret", () => {
        expect(detectSlash("/rev", 4)).toEqual({
            query: "rev",
            start: 0,
            end: 4,
        });
        expect(detectSlash("/", 1)).toEqual({ query: "", start: 0, end: 1 });
    });

    it("does not trigger on a path", () => {
        expect(detectSlash("/usr/bin", 8)).toBeNull();
    });

    it("does not trigger after whitespace or mid-text", () => {
        expect(detectSlash("/review stuff", 9)).toBeNull();
        expect(detectSlash("hello /rev", 10)).toBeNull();
        expect(detectSlash("hello", 5)).toBeNull();
    });
});

describe("splitCommandArgs and expandCustomCommand", () => {
    it("splits honouring quotes", () => {
        expect(splitCommandArgs(`a "b c" 'd e' f`)).toEqual([
            "a",
            "b c",
            "d e",
            "f",
        ]);
        expect(splitCommandArgs(`a "unterminated`)).toEqual([
            "a",
            "unterminated",
        ]);
    });

    it("expands $ARGUMENTS, $@ and positionals", () => {
        expect(expandCustomCommand("$ARGUMENTS|$@|$1|$2", "a b")).toBe(
            "a b|a b|a|b",
        );
        expect(expandCustomCommand("${1}-${2}", "a")).toBe("a-");
    });

    it("expands multi-digit positionals first", () => {
        const args = "1 2 3 4 5 6 7 8 9 10";
        expect(expandCustomCommand("$10 and $1", args)).toBe("10 and 1");
    });

    it("applies defaults for missing or empty arguments", () => {
        expect(expandCustomCommand("${2:-fallback}", "a")).toBe("fallback");
        expect(expandCustomCommand("${2:-fallback}", "a b")).toBe("b");
        expect(expandCustomCommand("${@:-none}", "")).toBe("none");
        expect(expandCustomCommand("${@:-none}", "x")).toBe("x");
    });

    it("slices the positional list", () => {
        expect(expandCustomCommand("${@:2}", "a b c")).toBe("b c");
        expect(expandCustomCommand("${@:2:2}", "a b c d")).toBe("b c");
        expect(expandCustomCommand("${@:9}", "a")).toBe("");
    });

    it("leaves unknown forms untouched and never rescans expansions", () => {
        expect(expandCustomCommand("${FOO} $1", "$2")).toBe("${FOO} $2");
        expect(expandCustomCommand("$1", "$2")).toBe("$2");
        expect(expandCustomCommand("${ARGUMENTS}", "a b")).toBe("a b");
    });
});

describe("expandSkillBody", () => {
    it("appends Arguments when nothing was substituted", () => {
        expect(expandSkillBody("Body", "do it")).toBe(
            "Body\n\nArguments: do it",
        );
        expect(expandSkillBody("Body $1", "do it")).toBe("Body do");
        expect(expandSkillBody("Body", "")).toBe("Body");
    });
});

describe("filterSlashCommands and applySlashCommand", () => {
    it("puts built-ins first, then commands, and shadows colliding skills", () => {
        const entries = slashEntries(catalog);
        expect(entries.map((e) => e.token)).toEqual([
            "goal",
            "loop",
            "compact",
            "context",
            "clear",
            "new",
            "btw",
            "pr-comments",
            "diff",
            "review",
            "skill:review",
            "deep",
        ]);
        expect(entries[0].kind).toBe("builtin");
        expect(entries[10].kind).toBe("skill");
    });

    it("filters by token, name and description; skill: restricts", () => {
        // The built-in /loop usage mentions --forever, which contains "rev".
        expect(filterSlashCommands(catalog, "rev").map((e) => e.token)).toEqual(
            ["loop", "review", "skill:review"],
        );
        expect(
            filterSlashCommands(catalog, "skill:rev").map((e) => e.token),
        ).toEqual(["skill:review"]);
        expect(filterSlashCommands(catalog, "go deep").length).toBeGreaterThan(
            0,
        );
        expect(filterSlashCommands(catalog, "")).toHaveLength(12);
        expect(filterSlashCommands(catalog, "zzz")).toEqual([]);
    });

    it("applies a picked entry with a trailing space", () => {
        const [entry] = filterSlashCommands(catalog, "deep");
        const slash = detectSlash("/de", 3);
        expect(slash).not.toBeNull();
        if (!slash || !entry) throw new Error("fixture");
        expect(applySlashCommand("/de", slash, entry)).toEqual({
            text: "/deep ",
            caret: 6,
        });
    });
});

describe("expandSlashPrompt", () => {
    it("expands a custom command first (priority over skill)", () => {
        expect(expandSlashPrompt("/review foo bar", catalog)).toBe(
            "Review foo bar against foo",
        );
    });

    it("forces the skill with the skill: prefix", () => {
        expect(expandSlashPrompt("/skill:review foo", catalog)).toBe(
            "Skill body foo",
        );
    });

    it("expands a plain skill and appends Arguments when unused", () => {
        expect(expandSlashPrompt("/deep dive now", catalog)).toBe(
            "Deep body\n\nArguments: dive now",
        );
    });

    it("leaves unknown slash words and plain text unchanged", () => {
        expect(expandSlashPrompt("/unknown x", catalog)).toBe("/unknown x");
        expect(expandSlashPrompt("/skill:nope x", catalog)).toBe(
            "/skill:nope x",
        );
        expect(expandSlashPrompt("plain text", catalog)).toBe("plain text");
    });
});
