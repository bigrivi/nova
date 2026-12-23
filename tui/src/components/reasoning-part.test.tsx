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

test("completed reasoning collapses behind its header", async () => {
    const setup = await testRender(
        <ReasoningPart part={COMPLETED} stateKey="m1:part:0" />,
        { width: 80, height: 10 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Thought (4.1s)");
    expect(frame).not.toContain("click or ctrl+o to expand");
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
            stateKey="m1:part:1"
        />,
        { width: 80, height: 10 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Thinking…");
    expect(frame).toContain("thinking it through");
    setup.renderer.destroy();
});

test("the chosen state survives a remount", async () => {
    const first = await testRender(
        <ReasoningPart part={COMPLETED} stateKey="m1:reasoning" />,
        { width: 80, height: 10 },
    );
    await first.flush();
    act(() => useExpandStore.getState().setChoice("m1:reasoning", true));
    await first.flush();
    expect(first.captureCharFrame()).toContain("private chain of thought");
    first.renderer.destroy();

    const second = await testRender(
        <ReasoningPart part={COMPLETED} stateKey="m1:reasoning" />,
        { width: 80, height: 10 },
    );
    await second.flush();
    expect(second.captureCharFrame()).toContain("private chain of thought");
    second.renderer.destroy();
});

test("Ctrl+O expands and collapses every reasoning part", async () => {
    const setup = await testRender(
        <ReasoningPart part={COMPLETED} stateKey="m1:reasoning-2" />,
        { width: 80, height: 10 },
    );
    await setup.flush();
    act(() => useExpandStore.getState().toggleAll());
    await setup.flush();
    expect(setup.captureCharFrame()).toContain("private chain of thought");

    act(() => useExpandStore.getState().toggleAll());
    await setup.flush();
    expect(setup.captureCharFrame()).not.toContain("private chain of thought");
    setup.renderer.destroy();
});
