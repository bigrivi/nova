import { expect, mock, test } from "bun:test";

import { mockedThemeModule } from "../test-utils/mocked-theme.ts";

mock.module("../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");
const { UserMessage } = await import("./UserMessage.tsx");
const { darkTheme } = await import("../themes/index.ts");
const { mixColor } = await import("../themes/color.ts");

test("an attachment shows under the bubble as a name, not as data", async () => {
    const setup = await testRender(
        <UserMessage
            message={{
                id: "m1",
                role: "user",
                status: "done",
                parts: [
                    { type: "text", text: "look at this", images: ["shot.png"] },
                ],
            }}
        />,
        { width: 60, height: 10 },
    );
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("look at this");
    expect(frame).toContain("▧ shot.png");
    expect(frame).not.toContain("base64");
});

test("a message without attachments has no chip", async () => {
    const setup = await testRender(
        <UserMessage
            message={{
                id: "m2",
                role: "user",
                status: "done",
                parts: [{ type: "text", text: "hello" }],
            }}
        />,
        { width: 60, height: 8 },
    );
    await setup.flush();
    expect(setup.captureCharFrame()).not.toContain("▧");
});

test("hovering a user message highlights its background", async () => {
    const setup = await testRender(
        <UserMessage
            message={{
                id: "m3",
                role: "user",
                status: "done",
                parts: [{ type: "text", text: "hover me" }],
            }}
        />,
        { width: 60, height: 10, enableMouseMovement: true },
    );
    const background = () => {
        const spans = setup.captureSpans();
        for (const line of spans.lines) {
            for (const span of line.spans) {
                if (span.text.includes("hover me")) {
                    return Array.from(span.bg.buffer).slice(0, 3);
                }
            }
        }
        throw new Error("message text not found in frame");
    };
    const rgb = (hex: string) =>
        [1, 3, 5].map((offset) =>
            Number.parseInt(hex.slice(offset, offset + 2), 16),
        );

    await setup.flush();
    const idle = background();

    await act(async () => {
        await setup.mockMouse.moveTo(5, 3);
    });
    await setup.flush();
    const hovered = background();
    expect(hovered).not.toEqual(idle);
    expect(hovered).toEqual(
        rgb(
            mixColor(
                darkTheme.background.raised,
                darkTheme.primary.base,
                0.16,
            ),
        ),
    );

    await act(async () => {
        await setup.mockMouse.moveTo(59, 9);
    });
    await setup.flush();
    expect(background()).toEqual(idle);
    setup.renderer.destroy();
});
