import { expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AssistantMessage } = await import("./AssistantMessage.tsx");
const { useExpandStore } = await import("../stores/expand-store.ts");

const MESSAGE = {
    id: "m1",
    role: "assistant" as const,
    status: "done" as const,
    parts: [
        {
            type: "tool-call" as const,
            toolCallId: "t1",
            toolName: "read",
            argsText: '{"filePath":"src/a.ts"}',
            args: { filePath: "src/a.ts" },
            outputText: "alpha",
            status: "done" as const,
        },
    ],
};

test("an exploration group's expanded state survives a remount", async () => {
    const first = await testRender(<AssistantMessage message={MESSAGE} />, {
        width: 80,
        height: 20,
    });
    await first.flush();
    expect(first.captureCharFrame()).not.toContain("src/a.ts");

    act(() => useExpandStore.getState().toggle("m1:explore:0"));
    await first.flush();
    expect(first.captureCharFrame()).toContain("src/a.ts");
    first.renderer.destroy();

    const second = await testRender(<AssistantMessage message={MESSAGE} />, {
        width: 80,
        height: 20,
    });
    await second.flush();
    expect(second.captureCharFrame()).toContain("src/a.ts");
    second.renderer.destroy();
});

test("Ctrl+O expands and collapses exploration groups", async () => {
    const setup = await testRender(<AssistantMessage message={MESSAGE} />, {
        width: 80,
        height: 20,
    });
    await setup.flush();
    expect(setup.captureCharFrame()).not.toContain("src/a.ts");

    act(() => useExpandStore.getState().toggleAll());
    await setup.flush();
    expect(setup.captureCharFrame()).toContain("src/a.ts");

    act(() => useExpandStore.getState().toggleAll());
    await setup.flush();
    expect(setup.captureCharFrame()).not.toContain("src/a.ts");
    setup.renderer.destroy();
});
