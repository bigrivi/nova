import { afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AppProvider } = await import("../context/app.tsx");
const { Composer } = await import("./Composer.tsx");
const { useTabStore } = await import("../stores/tab-store.ts");
const { selectTab } = await import("../lib/tab-actions.ts");
const { clearAllDrafts } = await import("../lib/composer-drafts.ts");

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 3; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

async function type(
    setup: { renderer: { stdin: { emit: (event: string, data: Buffer) => void } } },
    text: string,
): Promise<void> {
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from(text));
    });
}

afterEach(() => {
    useTabStore.getState().reset();
    clearAllDrafts();
});

test("each tab keeps its own composer text", async () => {
    const first = useTabStore.getState().create({ sessionId: "sA" });
    const second = useTabStore.getState().create({ sessionId: "sB" });
    act(() => selectTab(first.id));

    const setup = await testRender(
        <AppProvider>
            <Composer onCommand={() => {}} />
        </AppProvider>,
        { width: 80, height: 10 },
    );
    await settle(setup);

    await type(setup, "first tab text");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("first tab text");

    act(() => selectTab(second.id));
    await settle(setup);
    expect(setup.captureCharFrame()).not.toContain("first tab text");

    await type(setup, "second tab text");
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("second tab text");

    act(() => selectTab(first.id));
    await settle(setup);
    const back = setup.captureCharFrame();
    expect(back).toContain("first tab text");
    expect(back).not.toContain("second tab text");

    act(() => selectTab(second.id));
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("second tab text");

    setup.renderer.destroy();
});
