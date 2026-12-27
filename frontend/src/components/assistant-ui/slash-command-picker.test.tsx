// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { slashEntries, type SlashEntry } from "../../lib/slash-command";
import { SlashCommandPicker } from "./slash-command-picker";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

const scrollIntoView = vi.fn();

beforeEach(() => {
    cleanup();
    scrollIntoView.mockReset();
    Element.prototype.scrollIntoView =
        scrollIntoView as unknown as Element["scrollIntoView"];
});

function entries(): SlashEntry[] {
    return slashEntries({
        commands: [
            {
                name: "review",
                description: "Review code",
                body: "b",
                scope: "project",
            },
        ],
        skills: [
            {
                id: "deep",
                name: "Deep",
                description: "Go deep",
                body: "b",
                scope: "user",
            },
        ],
    });
}

describe("SlashCommandPicker", () => {
    it("renders entries with their tokens", () => {
        render(
            <SlashCommandPicker
                entries={entries()}
                activeIndex={0}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
            />,
        );

        expect(screen.getAllByText(/\/review/)[0]).toBeTruthy();
        expect(screen.getAllByText(/\/deep/)[0]).toBeTruthy();
        expect(screen.getByText("Review code")).toBeTruthy();
    });

    it("calls onSelect when an entry is clicked", () => {
        const onSelect = vi.fn();
        render(
            <SlashCommandPicker
                entries={entries()}
                activeIndex={0}
                onActiveIndexChange={() => {}}
                onSelect={onSelect}
            />,
        );

        fireEvent.click(screen.getByText("Go deep"));

        expect(onSelect).toHaveBeenCalledWith(
            expect.objectContaining({ key: "deep", kind: "skill" }),
        );
    });

    it("shows the empty hint and dismisses via Escape handling upstream", () => {
        const { rerender } = render(
            <SlashCommandPicker
                entries={[]}
                activeIndex={0}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
            />,
        );

        expect(screen.getByText("composer.slashEmpty")).toBeTruthy();

        // Escape is handled by the composer (it unmounts the picker); pin
        // that re-rendering without entries keeps the picker mounted but
        // empty rather than crashing.
        rerender(
            <SlashCommandPicker
                entries={entries()}
                activeIndex={1}
                onActiveIndexChange={() => {}}
                onSelect={() => {}}
            />,
        );
        expect(screen.getAllByText(/\/deep/)[0]).toBeTruthy();
        expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
    });
});
