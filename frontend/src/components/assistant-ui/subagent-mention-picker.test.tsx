// @vitest-environment jsdom
//
// Pins the picker's keyboard-navigation scroll. The composer moves the
// highlight with the arrow keys while the list is height-capped and scrolls, so
// the active row must be brought back into view — otherwise the selection walks
// off the visible area and the user cannot see what Enter will pick.

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { NovaAgent } from "../../types/nova";
import { SubagentMentionPicker } from "./subagent-mention-picker";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

function agent(key: string): NovaAgent {
    return {
        key,
        name: key,
        description: "",
        model: "m",
        provider: "p",
        parents: [],
        created_at: 0,
        updated_at: 0,
        kind: "sub",
        mode: "subagent",
        editable_fields: [],
    };
}

const scrollIntoView = vi.fn();

beforeEach(() => {
    cleanup();
    scrollIntoView.mockReset();
    Element.prototype.scrollIntoView =
        scrollIntoView as unknown as Element["scrollIntoView"];
});

describe("SubagentMentionPicker", () => {
    it("scrolls the active option into view when the highlight moves", () => {
        const { rerender } = render(
            <SubagentMentionPicker
                agents={[agent("a"), agent("b"), agent("c")]}
                activeIndex={2}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
            />,
        );

        expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });

        scrollIntoView.mockClear();
        rerender(
            <SubagentMentionPicker
                agents={[agent("a"), agent("b"), agent("c")]}
                activeIndex={0}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
            />,
        );

        expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
    });

    it("renders the Files group with a global highlight across groups", () => {
        const onSelectFile = vi.fn();
        render(
            <SubagentMentionPicker
                agents={[agent("a")]}
                files={["src/components/Button.tsx"]}
                activeIndex={1}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
                onSelectFile={onSelectFile}
            />,
        );

        expect(screen.getByText("composer.subagentMentionTitle")).toBeTruthy();
        expect(screen.getByText("composer.mentionFiles")).toBeTruthy();
        const options = screen.getAllByRole("option");
        expect(options).toHaveLength(2);
        // activeIndex is global: index 1 lands on the file row, not the agent.
        expect(options[0]!.getAttribute("aria-selected")).toBe("false");
        expect(options[1]!.getAttribute("aria-selected")).toBe("true");
        expect(
            screen.getByText("src/components/Button.tsx"),
        ).toBeTruthy();

        fireEvent.click(screen.getByText("src/components/Button.tsx"));
        expect(onSelectFile).toHaveBeenCalledWith(
            "src/components/Button.tsx",
        );
    });
});
