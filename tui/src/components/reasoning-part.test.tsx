import { expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { ReasoningPart } = await import("./parts/ReasoningPart.tsx");
const { useExpandStore } = await import("../stores/expand-store.ts");

const COMPLETED = {
    type: "reasoning" as const,
    text: "private chain of thought",
    completed: true,
    elapsedMs: 4100,
};

test("completed reasoning keeps its body visible", async () => {
    const setup = await testRender(<ReasoningPart part={COMPLETED} />, {
        width: 80,
        height: 10,
    });
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Thought (4.1s)");
    expect(frame).toContain("private chain of thought");
    expect(frame).not.toContain("▸");
    expect(frame).not.toContain("▾");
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

test("Ctrl+O does not hide reasoning content", async () => {
    const setup = await testRender(<ReasoningPart part={COMPLETED} />, {
        width: 80,
        height: 10,
    });
    await setup.flush();
    act(() => useExpandStore.getState().toggleAll());
    await setup.flush();
    expect(setup.captureCharFrame()).toContain("private chain of thought");
    setup.renderer.destroy();
});
