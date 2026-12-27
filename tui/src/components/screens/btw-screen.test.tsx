import { expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { BtwScreen } = await import("./BtwScreen.tsx");
const { useScreenStore } = await import("../../stores/screen-store.ts");

async function settle(setup: {
    flush: () => Promise<void>;
}): Promise<void> {
    for (let pass = 0; pass < 6; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 20));
    }
}

test("shows Thinking… while the answer is in flight", async () => {
    let release: (value: { answer: string }) => void = () => {};
    const pending = new Promise<{ answer: string }>((resolve) => {
        release = resolve;
    });
    const setup = await testRender(
        <BtwScreen question="why three?" sessionId="s1" ask={() => pending} />,
        { width: 100, height: 30 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Thinking…");
    release({ answer: "delayed" });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("delayed");
    setup.renderer.destroy();
});

test("renders the answer under the question with an esc hint", async () => {
    const asked: [string, string][] = [];
    const setup = await testRender(
        <BtwScreen
            question="why three attempts?"
            sessionId="s1"
            ask={async (sessionId, question) => {
                asked.push([sessionId, question]);
                return { answer: "to ride out transient failures" };
            }}
        />,
        { width: 100, height: 30 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(asked).toEqual([["s1", "why three attempts?"]]);
    expect(frame).toContain("why three attempts?");
    expect(frame).toContain("to ride out transient failures");
    expect(frame).toContain("esc back");
    setup.renderer.destroy();
});

test("renders the error when the answer fails", async () => {
    const setup = await testRender(
        <BtwScreen
            question="why three?"
            sessionId="s1"
            ask={async () => {
                throw new Error("upstream unavailable");
            }}
        />,
        { width: 100, height: 30 },
    );
    await settle(setup);
    const frame = setup.captureCharFrame();
    expect(frame).toContain("upstream unavailable");
    expect(frame).toContain("esc back");
    setup.renderer.destroy();
});

test("escape closes the screen", async () => {
    useScreenStore.setState({ current: { kind: "btw", question: "q?" } });
    const setup = await testRender(
        <BtwScreen
            question="q?"
            sessionId="s1"
            ask={async () => ({ answer: "a" })}
        />,
        { width: 100, height: 30 },
    );
    await settle(setup);
    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b"));
    });
    await settle(setup);
    expect(useScreenStore.getState().current).toBeNull();
    setup.renderer.destroy();
});
