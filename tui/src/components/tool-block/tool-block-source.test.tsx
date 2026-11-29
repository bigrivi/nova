import { expect, mock, test } from "bun:test";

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

async function render(expanded = false) {
    useExpandStore.setState({ all: expanded, flipped: {} });
    const setup = await testRender(<ToolBlock part={PART} />, {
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
