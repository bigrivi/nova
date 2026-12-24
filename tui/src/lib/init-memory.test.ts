import { describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { initMemoryOpenSession } from "./init-memory.ts";

// Real tmp dirs, matching custom-commands.test.ts: no fs mocking to leak
// process-wide, and the wx-flag write path is exercised for real.
function makeWorkspace(): string {
    return mkdtempSync(join(tmpdir(), "nova-init-"));
}

describe("initMemoryOpenSession", () => {
    test("creates AGENTS.md with title and placeholder sections", async () => {
        const workspace = makeWorkspace();

        const message = await initMemoryOpenSession(workspace);

        expect(message).toBe("Created AGENTS.md");
        const body = readFileSync(join(workspace, "AGENTS.md"), "utf-8");
        expect(body).toContain("# Project Instructions");
        expect(body).toContain("## Tech Stack");
        expect(body).toContain("## Common Commands");
        expect(body).toContain("## Conventions");
        expect(body).toContain("## Off Limits");
    });

    test("existing AGENTS.md is kept and named in the prompt", async () => {
        const workspace = makeWorkspace();
        writeFileSync(join(workspace, "AGENTS.md"), "Mine.\n", "utf-8");

        const message = await initMemoryOpenSession(workspace);

        expect(message).toContain("AGENTS.md already exists");
        expect(readFileSync(join(workspace, "AGENTS.md"), "utf-8")).toBe(
            "Mine.\n",
        );
    });

    test("any other instruction file blocks creation", async () => {
        const workspace = makeWorkspace();
        writeFileSync(join(workspace, "CLAUDE.md"), "Claude rule.\n", "utf-8");

        const message = await initMemoryOpenSession(workspace);

        expect(message).toContain("CLAUDE.md already exists");
        expect(existsSync(join(workspace, "AGENTS.md"))).toBe(false);
    });
});
