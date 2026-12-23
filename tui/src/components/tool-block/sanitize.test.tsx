import { expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { ToolBlock } = await import("../ToolBlock.tsx");

async function toolFrame(part: {
    type: "tool-call";
    toolCallId: string;
    toolName: string;
    argsText: string;
    args: Record<string, unknown> | null;
    outputText: string;
    status: "running" | "blocked" | "done" | "error";
}): Promise<string> {
    const setup = await testRender(<ToolBlock part={part} />, {
        width: 90,
        height: 12,
    });
    for (let pass = 0; pass < 3; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
    return setup.captureCharFrame();
}

async function frame(outputText: string): Promise<string> {
    return toolFrame({
        type: "tool-call",
        toolCallId: "t1",
        toolName: "shell",
        argsText: "",
        args: { command: "echo hi" },
        outputText,
        status: "done",
    });
}

test("tool output reaches the screen without terminal control sequences", async () => {
    const rendered = await frame("plain\n\x1b]52;c;AAAA\x07clipboard\n\x1b[2Jdone");
    expect(rendered).not.toContain("\x1b");
    expect(rendered).toContain("plain");
    expect(rendered).toContain("clipboard");
    expect(rendered).toContain("done");
    // the OSC payload must not leak into the frame
    expect(rendered).not.toContain("AAAA");
});

test("several streaming edit calls each show a preparing block", async () => {
    const parts = Array.from({ length: 4 }, (_, index) => ({
        type: "tool-call" as const,
        toolCallId: `edit-${index}`,
        toolName: "edit",
        argsText: "",
        args: null,
        outputText: "",
        status: "running" as const,
    }));
    const setup = await testRender(
        <box flexDirection="column">
            {parts.map((part) => (
                <ToolBlock key={part.toolCallId} part={part} />
            ))}
        </box>,
        { width: 90, height: 20 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame.split("Preparing edit…").length - 1).toBe(4);
    setup.renderer.destroy();
});

test("a write still being composed says it is preparing", async () => {
    const rendered = await toolFrame({
        type: "tool-call",
        toolCallId: "w1",
        toolName: "write",
        argsText: "",
        args: null,
        outputText: "",
        status: "running",
    });
    expect(rendered).toContain("Preparing write");
});

test("a carriage-return progress line shows only its final frame", async () => {
    const rendered = await frame("10%\r50%\r100%");
    expect(rendered).toContain("100%");
    expect(rendered).not.toContain("10%");
});
