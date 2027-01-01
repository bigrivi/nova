// @vitest-environment jsdom

import { describe, expect, it } from "vitest";

import {
    isEditableElement,
    isNewChatShortcut,
    isSettingsShortcut,
    isShortcutsHelpShortcut,
} from "./shortcuts";

describe("isNewChatShortcut", () => {
    it("accepts Cmd+N and Ctrl+N, case-insensitively", () => {
        expect(
            isNewChatShortcut({ key: "n", metaKey: true, ctrlKey: false }),
        ).toBe(true);
        expect(
            isNewChatShortcut({ key: "N", metaKey: false, ctrlKey: true }),
        ).toBe(true);
    });

    it("rejects plain n and shifted or Alt-modified presses", () => {
        expect(
            isNewChatShortcut({ key: "n", metaKey: false, ctrlKey: false }),
        ).toBe(false);
        expect(
            isNewChatShortcut({
                key: "n",
                metaKey: true,
                ctrlKey: false,
                shiftKey: true,
            }),
        ).toBe(false);
        expect(
            isNewChatShortcut({
                key: "n",
                metaKey: true,
                ctrlKey: false,
                altKey: true,
            }),
        ).toBe(false);
    });
});

describe("isSettingsShortcut", () => {
    it("accepts Cmd+, and Ctrl+,", () => {
        expect(
            isSettingsShortcut({ key: ",", metaKey: true, ctrlKey: false }),
        ).toBe(true);
        expect(
            isSettingsShortcut({ key: ",", metaKey: false, ctrlKey: true }),
        ).toBe(true);
    });

    it("rejects plain comma and Alt-modified presses", () => {
        expect(
            isSettingsShortcut({ key: ",", metaKey: false, ctrlKey: false }),
        ).toBe(false);
        expect(
            isSettingsShortcut({
                key: ",",
                metaKey: true,
                ctrlKey: false,
                altKey: true,
            }),
        ).toBe(false);
    });
});

describe("isShortcutsHelpShortcut", () => {
    it("accepts plain ? including the Shift that produces it", () => {
        expect(
            isShortcutsHelpShortcut({
                key: "?",
                metaKey: false,
                ctrlKey: false,
                shiftKey: true,
            }),
        ).toBe(true);
    });

    it("rejects ? with Cmd/Ctrl/Alt and other keys", () => {
        expect(
            isShortcutsHelpShortcut({ key: "?", metaKey: true, ctrlKey: false }),
        ).toBe(false);
        expect(
            isShortcutsHelpShortcut({ key: "?", metaKey: false, ctrlKey: true }),
        ).toBe(false);
        expect(
            isShortcutsHelpShortcut({
                key: "?",
                metaKey: false,
                ctrlKey: false,
                altKey: true,
            }),
        ).toBe(false);
        expect(
            isShortcutsHelpShortcut({ key: "a", metaKey: false, ctrlKey: false }),
        ).toBe(false);
    });
});

describe("isEditableElement", () => {
    it("is true for input, textarea, select and contenteditable", () => {
        const input = document.createElement("input");
        const textarea = document.createElement("textarea");
        const select = document.createElement("select");
        const editable = document.createElement("div");
        editable.contentEditable = "true";
        // jsdom keeps the property out of the attribute isContentEditable reads.
        editable.setAttribute("contenteditable", "true");
        expect(isEditableElement(input)).toBe(true);
        expect(isEditableElement(textarea)).toBe(true);
        expect(isEditableElement(select)).toBe(true);
        expect(isEditableElement(editable)).toBe(true);
    });

    it("is false for buttons, plain divs and non-elements", () => {
        expect(isEditableElement(document.createElement("button"))).toBe(false);
        expect(isEditableElement(document.createElement("div"))).toBe(false);
        expect(isEditableElement(null)).toBe(false);
        expect(isEditableElement(window)).toBe(false);
    });
});
