import { afterEach, expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { AskUserCard } = await import("./AskUserCard.tsx");

const QUESTION = {
    id: "q1",
    header: "Pick one",
    question: "Which branch?",
    inputType: "text" as const,
    options: [],
    multiple: false,
    required: false,
};

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 3; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 30));
    }
}

let cancelled = 0;

afterEach(() => {
    cancelled = 0;
});

test("one escape warns, a second escape cancels the question", async () => {
    const setup = await testRender(
        <AskUserCard
            questions={[QUESTION]}
            onSubmit={() => {}}
            onCancel={() => {
                cancelled += 1;
            }}
        />,
        { width: 80, height: 16 },
    );
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("esc cancel (twice)");

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b"));
    });
    await settle(setup);
    expect(cancelled).toBe(0);
    expect(setup.captureCharFrame()).toContain("Press esc again");

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b"));
    });
    await settle(setup);
    expect(cancelled).toBe(1);
    setup.renderer.destroy();
});

test("typing between the two escapes resets the cancel warning", async () => {
    const setup = await testRender(
        <AskUserCard
            questions={[QUESTION]}
            onSubmit={() => {}}
            onCancel={() => {
                cancelled += 1;
            }}
        />,
        { width: 80, height: 16 },
    );
    await settle(setup);

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b"));
    });
    await settle(setup);
    expect(setup.captureCharFrame()).toContain("Press esc again");

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("x"));
    });
    await settle(setup);
    expect(setup.captureCharFrame()).not.toContain("Press esc again");

    await act(async () => {
        setup.renderer.stdin.emit("data", Buffer.from("\x1b"));
    });
    await settle(setup);
    expect(cancelled).toBe(0);
    setup.renderer.destroy();
});
