import { expect, mock, test } from "bun:test";
import { mockedThemeModule } from "../../test-utils/mocked-theme.ts";

mock.module("../../context/theme.tsx", mockedThemeModule);

const { testRender } = await import("@opentui/react/test-utils");
const { HelpScreen, helpLines } = await import("./HelpScreen.tsx");

test("help lists every command and the keyboard shortcuts", () => {
    const lines = helpLines().join("\n");
    expect(lines).toContain("/help");
    expect(lines).toContain("/sessions");
    expect(lines).toContain("Keyboard");
    expect(lines).toContain("Ctrl+O");
    expect(lines).toContain("Shift+Tab");
    expect(lines).not.toContain("install-skill");
});

test("the help screen renders its heading and commands", async () => {
    const setup = await testRender(<HelpScreen />, { width: 100, height: 32 });
    await setup.flush();
    const frame = setup.captureCharFrame();
    expect(frame).toContain("Help");
    expect(frame).toContain("/new");
    setup.renderer.destroy();
});
