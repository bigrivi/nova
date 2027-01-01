/**
 * Pure matchers for shell-level global shortcuts (the palette has its own
 * `isPaletteShortcut` in `command-palette.ts`).
 */

export interface ShortcutKeyEvent {
    key: string;
    metaKey: boolean;
    ctrlKey: boolean;
    altKey?: boolean;
    shiftKey?: boolean;
}

/** Cmd/Ctrl+N with no other modifier: start a new chat. */
export function isNewChatShortcut(event: ShortcutKeyEvent): boolean {
    return (
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        !event.shiftKey &&
        event.key.toLowerCase() === "n"
    );
}

/** Cmd/Ctrl+, with no other modifier: open settings. */
export function isSettingsShortcut(event: ShortcutKeyEvent): boolean {
    return (
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        !event.shiftKey &&
        event.key === ","
    );
}

/**
 * Plain "?" (no Cmd/Ctrl/Alt): toggle the shortcuts help dialog. Shift is
 * required to type "?" on most layouts, so it is deliberately not rejected.
 */
export function isShortcutsHelpShortcut(event: ShortcutKeyEvent): boolean {
    return (
        !event.metaKey && !event.ctrlKey && !event.altKey && event.key === "?"
    );
}

/** Whether a keydown target is a place where typing must stay untouched. */
export function isEditableElement(target: EventTarget | null): boolean {
    if (typeof HTMLElement === "undefined" || !(target instanceof HTMLElement)) {
        return false;
    }
    if (target.isContentEditable) return true;
    // jsdom does not implement isContentEditable; honour the attribute too.
    const editable = target.getAttribute("contenteditable");
    if (editable !== null && editable.toLowerCase() !== "false") {
        return true;
    }
    return (
        target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT"
    );
}
