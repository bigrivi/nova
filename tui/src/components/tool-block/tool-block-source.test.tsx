import { expect, mock, test } from "bun:test";
import type { ComponentProps } from "react";

import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { ToolBlock } = await import("../ToolBlock.tsx");
const { RESULT_LIMITS } = await import("./format/text.ts");
const { useExpandStore } = await import("../../stores/expand-store.ts");

const CODE = Array.from({ length: 20 }, (_, index) => `print(${index})`);

const PART = {
    type: "tool-call" as const,
    toolCallId: "call-1",
    toolName: "code_run",
    argsText: "",
    args: { code: CODE.join("\n"), description: "Print numbers" },
    outputText: "0\n1\n",
    status: "done" as const,
};

async function render(
    expanded = false,
    part: ComponentProps<typeof ToolBlock>["part"] = PART,
) {
    useExpandStore.setState({ all: expanded, flipped: {} });
    const setup = await testRender(<ToolBlock part={part} />, {
        width: 80,
        height: 40,
    });
    await setup.flush();
    return setup;
}

test("code_run previews the first lines it runs", async () => {
    const setup = await render();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Print numbers");
    expect(frame).toContain("print(0)");
    expect(frame).toContain(
        `+${CODE.length - RESULT_LIMITS.codePreview} lines`,
    );
    expect(frame).not.toContain("print(19)");
});

const SHELL_PART = {
    type: "tool-call" as const,
    toolCallId: "call-shell-1",
    toolName: "shell",
    argsText: "",
    args: { command: "cd /repo && python3 - <<'EOF'\nimport x\nprint(1)\nEOF" },
    outputText: "out0\nout1\nout2\nout3\nout4\nout5\n",
    status: "done" as const,
};

test("shell heredoc stays hidden until expanded, with one expand hint", async () => {
    const setup = await render(false, SHELL_PART);
    let frame = setup.captureCharFrame();
    expect(frame).toContain("Ran");
    expect(frame).toContain("cd /repo && python3 - <<'EOF'…");
    expect(frame).toContain("out5");
    expect(frame.split("[expand]")).toHaveLength(2);
    expect(frame).not.toContain("import x");
    expect(frame).not.toContain("print(1)");
    expect(frame).not.toMatch(/^\s*EOF\s*$/m);

    await act(async () => {
        await setup.mockMouse.click(4, 1);
    });
    await setup.flush();

    frame = setup.captureCharFrame();
    expect(frame).toContain("import x");
    expect(frame).toContain("print(1)");
    expect(frame).toMatch(/^\s*EOF\s*$/m);
    expect(frame).not.toContain("[expand]");
});

const LONG_TAIL = "FINAL_SENTINEL_TOKEN";
const LONG_SHELL_PART = {
    ...SHELL_PART,
    toolCallId: "call-shell-2",
    args: {
        command: `cd /repo && echo ${"x".repeat(120)} && echo ${LONG_TAIL}`,
    },
    outputText: "ok\n",
};

test("a long shell command folds to at most two title rows", async () => {
    const setup = await render(false, LONG_SHELL_PART);
    const rows = setup
        .captureCharFrame()
        .split("\n")
        .filter((line) => line.trim().length > 0);
    const ranRow = rows.findIndex((line) => line.includes("Ran"));
    const okRow = rows.findIndex((line) => line.includes("ok"));
    expect(ranRow).toBeGreaterThanOrEqual(0);
    expect(okRow).toBeGreaterThan(ranRow);
    expect(okRow - ranRow).toBeLessThanOrEqual(2);
    expect(rows.join("\n")).toContain("…");
    expect(rows.join("\n")).not.toContain(LONG_TAIL);

    await act(async () => {
        await setup.mockMouse.click(4, 1);
    });
    await setup.flush();
    expect(setup.captureCharFrame()).toContain(LONG_TAIL);
});

test("clicking the header expands just this block", async () => {
    const setup = await render();
    expect(setup.captureCharFrame()).not.toContain("print(19)");

    await act(async () => {
        await setup.mockMouse.click(4, 1);
    });
    await setup.flush();

    expect(setup.captureCharFrame()).toContain("print(19)");
    expect(useExpandStore.getState().flipped["call-1"]).toBe(true);
});
