import { expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { ReasoningPart } = await import("./parts/ReasoningPart.tsx");

test("completed reasoning collapses behind its header", async () => {
    const setup = await testRender(
        <ReasoningPart
            part={{
                type: "reasoning",
                text: "private chain of thought",
                completed: true,
                elapsedMs: 4100,
            }}
        />,
        { width: 80, height: 10 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Thought (4.1s)");
    expect(frame).toContain("click to expand");
    expect(frame).not.toContain("private chain of thought");
    setup.renderer.destroy();
});

test("reasoning still in progress stays visible", async () => {
    const setup = await testRender(
        <ReasoningPart
            part={{
                type: "reasoning",
                text: "thinking it through",
                completed: false,
                elapsedMs: null,
            }}
        />,
        { width: 80, height: 10 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Thinking…");
    expect(frame).toContain("thinking it through");
    setup.renderer.destroy();
});
