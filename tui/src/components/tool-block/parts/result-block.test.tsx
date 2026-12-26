import { expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../../../test-utils/mocked-theme.ts";

mock.module("../../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { ResultBlock } = await import("./ResultBlock.tsx");
const { getRenderer } = await import("../registry.ts");
const { RESULT_LIMITS } = await import("../format/text.ts");

async function render(
    view: Parameters<typeof ResultBlock>[0]["view"],
    expanded = false,
    onToggle?: () => void,
) {
    const setup = await testRender(
        <ResultBlock view={view} expanded={expanded} onToggle={onToggle} />,
        { width: 80, height: 40 },
    );
    await setup.flush();
    return setup;
}

async function frame(setup: Awaited<ReturnType<typeof render>>) {
    return setup
        .captureCharFrame()
        .split("\n")
        .filter((line) => line.trim().length > 0);
}

const many = (n: number) => Array.from({ length: n }, (_, index) => `line ${index}`);

test("twenty lines fold to three plus a counted hint", async () => {
    const lines = await frame(
        await render({
            kind: "lines",
            lines: many(20),
            hiddenAt: "bottom",
            limit: 3,
        }),
    );
    expect(lines.filter((line) => line.includes("line "))).toHaveLength(3);
    expect(lines.at(-1)).toContain("+17 lines");
});

test("the hint carries a clickable expand label", async () => {
    let toggles = 0;
    const setup = await render(
        { kind: "lines", lines: many(20), hiddenAt: "bottom", limit: 3 },
        false,
        () => {
            toggles += 1;
        },
    );
    const lines = await frame(setup);
    const hint = lines.findIndex((line) => line.includes("[expand]"));
    expect(hint).toBeGreaterThan(0);

    const { act } = await import("react");
    await act(async () => {
        await setup.mockMouse.click(lines[hint]!.indexOf("[expand]") + 1, hint);
    });
    expect(toggles).toBe(1);
});

test("expanding shows every line and drops the label", async () => {
    const lines = await frame(
        await render(
            { kind: "lines", lines: many(20), hiddenAt: "bottom", limit: 3 },
            true,
            () => {},
        ),
    );
    expect(lines.filter((line) => line.includes("line "))).toHaveLength(20);
    expect(lines.join("\n")).not.toContain("[expand]");
});

test("a top fold keeps the tail and puts the hint first", async () => {
    const lines = await frame(
        await render({
            kind: "lines",
            lines: many(20),
            hiddenAt: "top",
            limit: 3,
        }),
    );
    expect(lines[0]).toContain("+17 lines");
    expect(lines.join("\n")).toContain("line 19");
    expect(lines.join("\n")).not.toContain("line 0\n");
});

test("a single hidden line is singular", async () => {
    const lines = await frame(
        await render({
            kind: "lines",
            lines: many(4),
            hiddenAt: "bottom",
            limit: 3,
        }),
    );
    expect(lines.at(-1)).toContain("+1 line ");
});

test("blank lines never reach the gutter", async () => {
    const lines = await frame(
        await render({
            kind: "lines",
            lines: ["a", "", "  ", "b"],
            hiddenAt: "bottom",
        }),
    );
    expect(lines.join("\n")).not.toMatch(/└\s*$/m);
});

test("renderers hand over complete output so the fold can count", async () => {
    const shell = getRenderer("shell");
    const ctx = {
        part: {} as never,
        args: { command: "ls" },
        status: "done" as const,
        outputText: many(25).join("\n"),
        width: 80,
        expanded: false,
    };
    const view = shell.result?.(ctx);
    expect(view?.kind).toBe("lines");
    if (view?.kind === "lines") {
        expect(view.lines).toHaveLength(25);
        expect(view.limit).toBe(RESULT_LIMITS.shellOk);
    }

    for (const [name, output] of [
        ["glob", `Found 2 files:\na.ts\nb.ts`],
        ["grep", `Found 2 matches:\na.ts:1: x\na.ts:2: y`],
        ["todo_write", ""],
        ["web_search", "line\nline\nline\nline"],
        ["some_mcp_tool", "a\nb\nc\nd"],
    ] as const) {
        const renderer = getRenderer(name);
        const args = renderer.parseArgs(name === "todo_write" ? { todos: [] } : {});
        const result = renderer.result?.({
            ...ctx,
            args: args ?? {},
            outputText: output,
            status: name === "some_mcp_tool" ? "running" : "done",
        });
        if (result?.kind === "lines") {
            expect({ name, complete: result.lines.length < RESULT_LIMITS.expandedMax })
                .toMatchObject({ name, complete: true });
        }
    }
});

test("collapsed lines truncate to the terminal width with an ellipsis", async () => {
    const longLine = `docs/configuration/settings.md:55: ${"x".repeat(200)} TAILSENTINEL`;
    const collapsed = (
        await frame(
            await render(
                { kind: "lines", lines: [longLine], hiddenAt: "top" },
            ),
        )
    ).join("\n");
    expect(collapsed).toContain("…");
    expect(collapsed).not.toContain("TAILSENTINEL");

    const expanded = (
        await frame(
            await render(
                { kind: "lines", lines: [longLine], hiddenAt: "top" },
                true,
                () => {},
            ),
        )
    ).join("\n");
    expect(expanded).toContain("TAILSENTINEL");
});

test("expanded wrapped lines keep the gutter on continuation rows", async () => {
    const longLine = Array.from({ length: 20 }, (_, i) => `word${i}`).join(" ");
    const rows = await frame(
        await render(
            { kind: "lines", lines: [longLine], hiddenAt: "top" },
            true,
            () => {},
        ),
    );
    const start = rows.findIndex((line) => line.includes("word0"));
    expect(start).toBeGreaterThanOrEqual(0);
    const contentRows = rows.filter((line) => line.includes("word"));
    expect(contentRows.length).toBeGreaterThan(1);
    expect(contentRows[0]!.startsWith("  └ ")).toBe(true);
    for (const row of contentRows.slice(1)) {
        expect(row.startsWith("    ")).toBe(true);
    }
});
