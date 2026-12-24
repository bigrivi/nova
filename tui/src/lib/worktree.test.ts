import { describe, expect, test } from "bun:test";
import {
    findWorktree,
    formatWorktreeList,
    parseWorktreePorcelain,
    removeRefusal,
    worktreeOpenSession,
    type GitExec,
} from "./worktree.ts";

const PORCELAIN = `worktree /repo
HEAD abc1234
branch refs/heads/main

worktree /managed/repo-feat+auth
HEAD def5678
branch refs/heads/worktree-feat+auth

worktree /bare.git
bare
`;

describe("parseWorktreePorcelain", () => {
    test("parses entries, branches and bare markers", () => {
        const entries = parseWorktreePorcelain(PORCELAIN);
        expect(entries).toHaveLength(3);
        expect(entries[0]).toEqual({
            path: "/repo",
            branch: "main",
            head: "abc1234",
            bare: false,
        });
        expect(entries[1]?.branch).toBe("worktree-feat+auth");
        expect(entries[2]).toEqual({
            path: "/bare.git",
            branch: "",
            head: "",
            bare: true,
        });
    });

    test("empty output parses to no entries", () => {
        expect(parseWorktreePorcelain("")).toEqual([]);
    });
});

describe("formatWorktreeList", () => {
    test("marks the current worktree", () => {
        const lines = formatWorktreeList(
            parseWorktreePorcelain(PORCELAIN),
            "/repo",
        ).split("\n");
        expect(lines[0]).toStartWith("* ");
        expect(lines[1]).toStartWith("  ");
        expect(lines[2]).toContain("(bare)");
    });
});

describe("findWorktree", () => {
    test("matches by flattened managed name", () => {
        const entries = parseWorktreePorcelain(PORCELAIN);
        expect(findWorktree(entries, "feat/auth")?.path).toBe(
            "/managed/repo-feat+auth",
        );
        expect(findWorktree(entries, "nope")).toBeNull();
    });
});

describe("removeRefusal", () => {
    test("dirty refuses, clean passes", () => {
        expect(removeRefusal(" M file.ts\n")).toContain("uncommitted");
        expect(removeRefusal("")).toBeNull();
    });
});

function fakeExec(responses: Map<string, string>): {
    exec: GitExec;
    calls: string[][];
} {
    const calls: string[][] = [];
    const exec: GitExec = (args) => {
        calls.push(args);
        const key = args.join(" ");
        if (key.startsWith("worktree list"))
            return { exitCode: 0, stdout: PORCELAIN, stderr: "" };
        if (key.startsWith("status"))
            return { exitCode: 0, stdout: responses.get("status") ?? "", stderr: "" };
        return { exitCode: 0, stdout: "", stderr: "" };
    };
    return { exec, calls };
}

describe("worktreeOpenSession", () => {
    test("list renders the porcelain output", () => {
        const { exec } = fakeExec(new Map());
        const out = worktreeOpenSession("", { cwd: "/repo", exec });
        expect(out).toContain("main");
        expect(out).toStartWith("*");
    });

    test("create only guides to nova -w, never switches in-page", () => {
        const { exec, calls } = fakeExec(new Map());
        const out = worktreeOpenSession("create feat/auth", {
            cwd: "/repo",
            exec,
        });
        expect(out).toContain("nova -w feat/auth");
        expect(calls).toHaveLength(0);
    });

    test("remove refuses a dirty worktree without removing", () => {
        const { exec, calls } = fakeExec(
            new Map([["status", " M dirty.ts\n"]]),
        );
        const out = worktreeOpenSession("remove feat/auth", {
            cwd: "/repo",
            exec,
        });
        expect(out).toContain("uncommitted");
        expect(calls.some((args) => args[0] === "worktree" && args[1] === "remove")).toBe(false);
    });

    test("remove clean worktree removes it and deletes the branch", () => {
        const { exec, calls } = fakeExec(new Map());
        const out = worktreeOpenSession("remove feat/auth", {
            cwd: "/repo",
            exec,
        });
        expect(out).toContain("Removed worktree worktree-feat+auth");
        expect(
            calls.some((args) => args.join(" ") === "worktree remove /managed/repo-feat+auth"),
        ).toBe(true);
        expect(
            calls.some((args) => args.join(" ") === "branch -D worktree-feat+auth"),
        ).toBe(true);
    });

    test("unknown subcommand prints usage", () => {
        const { exec } = fakeExec(new Map());
        expect(worktreeOpenSession("bogus", { cwd: "/repo", exec })).toContain(
            "Usage:",
        );
    });
});
