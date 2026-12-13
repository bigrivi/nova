/** Generic searchable list: filter input + ↑↓ cursor + Enter confirm + Escape close.
 *
 * The scrollbox owns the viewport, so the mouse wheel scrolls natively; the
 * cursor row is scrolled back into view whenever it moves.
 */
import type { InputRenderable, ScrollBoxRenderable } from "@opentui/core";
import { useKeyboard, useTerminalDimensions } from "@opentui/react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTheme } from "../../context/theme.tsx";
import { buildRows, rowOf } from "./list-nav.ts";
import { ScreenPanel } from "./ScreenPanel.tsx";

export type SearchableItem = {
    /** Row text, and the default search text. */
    label: string;
    /** Handed to `onSelect` and matched against `defaultValue`. */
    value: string;
    /** Optional group label; a header row is drawn at each group boundary. */
    group?: string;
};

/** The subset of the key event a list shortcut cares about. */
export type SearchableKey = {
    name: string;
    ctrl?: boolean;
    shift?: boolean;
    meta?: boolean;
};

const VIEWPORT_ROWS = 12;
/** Rows the panel spends before and after the list: padding (4), title, input
 *  and footer (3), status bar (2) and the app's bottom margin (1). */
const CHROME_ROWS = 10;
/** Leading gutter every row shares, so group headers line up with labels. */
const MARKER_WIDTH = 3;

// MouseButton is not exported from @opentui/core's root entry.
const LEFT_BUTTON = 0;

function labelMatches(label: string, query: string): boolean {
    return label.toLowerCase().includes(query.toLowerCase());
}

export function SearchableList<T extends SearchableItem>({
    title,
    items,
    filter,
    renderLabel,
    marker,
    onSelect,
    onClose,
    emptyText = "(empty)",
    defaultValue,
    onKeyAction,
    onSelectionChange,
    confirmValue = null,
    confirmLabel = "Press ctrl+d again to confirm",
    footerHints,
}: {
    title: string;
    items: T[];
    /** Replace the default case-insensitive `label` match. */
    filter?: (item: T, query: string) => boolean;
    /** Row text when `label` alone is not enough (e.g. a trailing timestamp). */
    renderLabel?: (item: T) => string;
    /** One glyph for the cursor column, drawn on rows that are not the cursor.
     *  The cursor keeps that column when it is on the row: losing the cursor to
     *  show a state mark is the wrong trade. */
    marker?: (item: T) => string | undefined;
    onSelect: (value: string) => void;
    onClose: () => void;
    emptyText?: string;
    /** The item whose value matches this string is marked as current. */
    defaultValue?: string;
    /** A shortcut that runs before the cursor/escape handling. Receives the
     *  live selected value; return true when handled to swallow the key. */
    onKeyAction?: (
        key: SearchableKey,
        selectedValue: string | undefined,
    ) => boolean;
    /** Fires with the live selected value whenever the cursor or filter moves. */
    onSelectionChange?: (value: string | undefined) => void;
    /** The row carrying this value renders as a destructive-confirm prompt. */
    confirmValue?: string | null;
    /** Prompt text on the confirm row, replacing its label. */
    confirmLabel?: string;
    /** Extra hint appended to the footer (` • ${footerHints}`). */
    footerHints?: string;
}) {
    const theme = useTheme();
    const dimensions = useTerminalDimensions();
    const [query, setQuery] = useState("");
    const [cursor, setCursor] = useState(() =>
        Math.max(
            0,
            items.findIndex((item) => item.value === defaultValue),
        ),
    );
    const inputRef = useRef<InputRenderable>(null);
    const scrollRef = useRef<ScrollBoxRenderable>(null);

    const filtered = useMemo(
        () =>
            items.filter((item) =>
                filter ? filter(item, query) : labelMatches(item.label, query),
            ),
        [items, filter, query],
    );
    // Deleting the last row (or a filter shrink) can leave the cursor past
    // the end: clamp to the new last row, which is the previous item. A
    // mid-list deletion keeps the index, landing on the next item.
    useEffect(() => {
        if (cursor > filtered.length - 1) {
            setCursor(Math.max(0, filtered.length - 1));
        }
    }, [cursor, filtered.length]);
    const rows = useMemo(
        () => buildRows(filtered, (item) => item.group),
        [filtered],
    );
    // A fixed 12-row viewport pushes the panel past the screen on short
    // terminals, which clipped the title and bled over the composer.
    const listRows = Math.max(
        1,
        Math.min(rows.length, VIEWPORT_ROWS, dimensions.height - CHROME_ROWS),
    );
    const live = useRef({ filtered, cursor });
    live.current = { filtered, cursor };
    // The callback is usually an inline arrow; pin it so the effect below
    // only fires on cursor/filter moves, not on every re-render.
    const selectionRef = useRef(onSelectionChange);
    selectionRef.current = onSelectionChange;

    useEffect(() => {
        selectionRef.current?.(filtered[cursor]?.value);
    }, [cursor, filtered]);

    useEffect(() => {
        let timer: ReturnType<typeof setTimeout> | undefined;
        let attempts = 0;
        // The offset this run started from. A delayed retry that finds a
        // different one means someone (wheel, keys) scrolled since: the
        // offset is theirs now, so the retry stays out instead of snapping
        // the list back to the cursor.
        const seenTop = scrollRef.current?.scrollTop ?? 0;
        let immediate = true;
        const reveal = () => {
            const box = scrollRef.current;
            if (!box) return;
            if (!immediate && box.scrollTop !== seenTop) return;
            immediate = false;
            // A short list has nothing to scroll, so this is not a pending layout.
            if (
                rows.length > box.height &&
                box.scrollHeight <= box.height &&
                attempts++ < 20
            ) {
                timer = setTimeout(reveal, 16);
                return;
            }
            const row = rowOf(rows, cursor);
            if (row < 0) return;
            const top = box.scrollTop;
            if (row < top) {
                box.scrollTop = row;
            } else if (row >= top + box.height) {
                box.scrollTop = row - box.height + 1;
            }
        };
        reveal();
        return () => {
            if (timer) clearTimeout(timer);
        };
    }, [cursor, filtered]);

    useKeyboard((key) => {
        const { filtered: list, cursor: cur } = live.current;
        if (onKeyAction) {
            const selected = list[cur]?.value;
            if (
                onKeyAction(
                    key as unknown as SearchableKey,
                    selected,
                )
            ) {
                (
                    key as unknown as { preventDefault?: () => void }
                ).preventDefault?.();
                return;
            }
        }
        if (key.name === "up" || key.name === "down") {
            if (list.length === 0) return;
            const dir = key.name === "up" ? -1 : 1;
            let index = cur + dir;
            if (index < 0) index = 0;
            if (index >= list.length) index = list.length - 1;
            if (index === cur) {
                // At the end of the list: keep scrolling so the group header
                // above the first row can come back into view.
                const box = scrollRef.current;
                if (box) {
                    box.scrollTop = Math.max(
                        0,
                        Math.min(
                            box.scrollTop + dir,
                            box.scrollHeight - box.height,
                        ),
                    );
                }
                return;
            }
            setCursor(index);
            return;
        }
        // Enter is the input's own onSubmit: the renderer runs global handlers
        // first, so selecting here too would submit twice.
        if (key.name === "escape") {
            onClose();
        }
    });

    return (
        <ScreenPanel>
            <text marginLeft={MARKER_WIDTH} fg={theme.primary.muted}>{title}</text>
            <input
                ref={inputRef}
                marginLeft={MARKER_WIDTH}
                flexGrow={1}
                focused
                marginTop={1}
                value={query}
                placeholder="Filter…"
                placeholderColor={theme.text.faint}
                textColor={theme.text.base}
                focusedTextColor={theme.text.base}
                onInput={(value) => {
                    setQuery(value);
                    setCursor(0);
                }}
                onSubmit={() => {
                    const { filtered: list, cursor: cur } = live.current;
                    const item = list[cur];
                    if (item) {
                        onSelect(item.value);
                    }
                }}
            />
            <scrollbox
                ref={scrollRef}
                height={listRows}
                flexShrink={1}
                minHeight={1}
                scrollY
                focusable={false}
                viewportCulling
                marginTop={1}
                scrollbarOptions={{ visible: false }}
            >
                {rows.map((entry, rowIndex) => {
                    if (entry.kind === "spacer") {
                        return <box key={`s:${rowIndex}`} height={1} />;
                    }
                    if (entry.kind === "header") {
                        return (
                            <text
                                key={`h:${rowIndex}`}
                                height={1}
                                fg={theme.primary.muted}
                                content={`${" ".repeat(MARKER_WIDTH)}${entry.label}`}
                            />
                        );
                    }
                    const isCursor = entry.index === cursor;
                    // Compare values: a filtered-out prefix shifts the indices.
                    const isCurrent = entry.item.value === defaultValue;
                    // A row awaiting a destructive second press: red fill with
                    // dark text, replacing both the label and the marker.
                    const isConfirm =
                        confirmValue != null &&
                        confirmValue !== "" &&
                        entry.item.value === confirmValue;
                    // On the accent band the row switches to the theme's paired
                    // foreground; the dot follows so it cannot sink into it.
                    const dotFg = isCursor
                        ? theme.primary.foreground
                        : theme.primary.base;
                    const itemFg = isConfirm
                        ? theme.background.base
                        : isCursor
                          ? theme.primary.foreground
                          : theme.text.base;
                    return (
                        <box
                            key={`i:${entry.index}`}
                            flexDirection="row"
                            width="100%"
                            height={1}
                            // Only the cursor row is banded; the current item is
                            // marked by `●` alone, so hovering paints it too.
                            backgroundColor={
                                isConfirm
                                    ? theme.feedback.error
                                    : isCursor
                                      ? theme.primary.base
                                      : undefined
                            }
                            onMouseOver={() => setCursor(entry.index)}
                            onMouseUp={(event) => {
                                if (event.button === LEFT_BUTTON) {
                                    onSelect(entry.item.value);
                                }
                            }}
                        >
                            <text
                                width={MARKER_WIDTH}
                                fg={
                                    isConfirm
                                        ? theme.background.base
                                        : isCurrent
                                          ? dotFg
                                          : theme.text.muted
                                }
                                content={
                                    isConfirm
                                        ? " ! "
                                        : isCurrent
                                          ? " ● "
                                          : (() => {
                                                const glyph = marker?.(entry.item);
                                                return glyph
                                                    ? ` ${glyph} `
                                                    : "   ";
                                            })()
                                }
                            />
                            <text
                                fg={itemFg}
                                content={
                                    isConfirm
                                        ? confirmLabel
                                        : renderLabel
                                          ? renderLabel(entry.item)
                                          : entry.item.label
                                }
                            />
                        </box>
                    );
                })}
                {filtered.length === 0 ? (
                    <text
                        height={1}
                        fg={theme.text.muted}
                        content={`${" ".repeat(MARKER_WIDTH)}${emptyText}`}
                    />
                ) : null}
            </scrollbox>
            <text marginLeft={MARKER_WIDTH} marginTop={1} fg={theme.text.muted}>
                {(filtered.length > 0
                    ? `↑↓ ${cursor + 1}/${filtered.length} • enter • esc`
                    : "↑↓ • enter • esc") +
                    (footerHints ? ` • ${footerHints}` : "")}
            </text>
        </ScreenPanel>
    );
}
