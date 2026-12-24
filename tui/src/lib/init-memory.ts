/** Create a starter AGENTS.md in the workspace root, never overwriting. */
import { existsSync } from "node:fs";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { WORKSPACE_DIR } from "../workspace.ts";

// Mirrors PROJECT_FILENAMES in novakit/prompt/project_instructions.py
// (re-exported by nova/prompt/project_instructions.py); keep in sync.
const PROJECT_FILENAMES = [
    "AGENTS.override.md",
    "AGENTS.md",
    "CLAUDE.md",
] as const;

const TEMPLATE = `# Project Instructions

## Tech Stack

- <!-- language, framework, runtime -->

## Common Commands

- <!-- build, test, lint, run -->

## Conventions

- <!-- naming, style, patterns to follow -->

## Off Limits

- <!-- files, commands, or areas to never touch -->
`;

/** Returns the line to show the user. */
export async function initMemoryOpenSession(
    workspaceDir: string = WORKSPACE_DIR,
): Promise<string> {
    for (const name of PROJECT_FILENAMES) {
        if (existsSync(join(workspaceDir, name))) {
            return `${name} already exists — not overwriting`;
        }
    }
    try {
        await writeFile(join(workspaceDir, "AGENTS.md"), TEMPLATE, {
            encoding: "utf-8",
            flag: "wx",
        });
    } catch (err) {
        if ((err as NodeJS.ErrnoException).code === "EEXIST") {
            return "AGENTS.md already exists — not overwriting";
        }
        throw err;
    }
    return "Created AGENTS.md";
}
