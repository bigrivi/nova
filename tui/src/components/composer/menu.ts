/** Composer menu publishing: mirrors the suggestions to the root overlay. */
import type { BoxRenderable } from "@opentui/core";
import {
    useEffect,
    useRef,
    type Dispatch,
    type RefObject,
    type SetStateAction,
} from "react";
import type { CommandSpec } from "../../commands.ts";
import type { MentionCandidate } from "../../lib/mentions.ts";
import { useMenuStore } from "../../stores/menu-store.ts";
import { MENU_CHROME, MENU_ROWS } from "../MenuOverlay.tsx";

/** Distinguishes composers, so one instance cannot clear another's menu. */
let composerInstances = 0;

/** One popup serves both menus; the mention list wins because an `@` token and
 *  a leading `/` cannot be active in the same composer text. */
export function composeMenuItems(
    mentions: MentionCandidate[],
    suggestions: CommandSpec[],
): CommandSpec[] {
    return mentions.length
        ? mentions.map((item) => ({
              id: item.value,
              label: item.label,
              description: item.hint,
              usage: item.label,
              aliases: [],
          }))
        : suggestions;
}

export function useComposerMenu({
    boxRef,
    card,
    menuItems,
    selectedIndex,
    setSelectedIndex,
    onPick,
}: {
    boxRef: RefObject<BoxRenderable | null>;
    card: boolean;
    menuItems: CommandSpec[];
    selectedIndex: number;
    setSelectedIndex: Dispatch<SetStateAction<number>>;
    onPick: (index: number) => void;
}): void {
    const instanceId = useRef(0);
    if (instanceId.current === 0) {
        instanceId.current = ++composerInstances;
    }
    // The root paints the menu (see MenuOverlay); the composer only owns its
    // state. Publishing here keeps one source of truth for which row is
    // selected.
    const menuKey = `${menuItems.length}:${selectedIndex}`;
    // Only the instance that published may clear: with a second composer mounted
    // (tests, or a future split view) an empty one would wipe a live menu.
    const publishedMenu = useRef(false);
    useEffect(() => {
        if (menuItems.length === 0) {
            if (publishedMenu.current) {
                publishedMenu.current = false;
                useMenuStore.getState().clear(instanceId.current);
            }
            return;
        }
        publishedMenu.current = true;
        const rows = Math.min(MENU_ROWS, menuItems.length);
        const box = boxRef.current;
        useMenuStore
            .getState()
            .show(
                menuItems,
                selectedIndex,
                rows + MENU_CHROME,
                {
                    x: box?.x ?? 0,
                    y: box?.y ?? 0,
                    width: box?.width ?? 0,
                    // Flush against the composer's outer top edge. In the card
                    // layout the composer sits one row inside the frame's
                    // border, so the menu has to stop one row higher.
                    edgeY: (box?.y ?? 0) - (card ? 1 : 0),
                },
                instanceId.current,
            );
    }, [menuKey]);

    // The composer moves when the textarea grows and when a turn ends. Poll the
    // measured box while the menu is open, the same way opencode does it (50 ms);
    // a stale anchor leaves the menu floating in the wrong place.
    const menuOpen = menuItems.length > 0;
    useEffect(() => {
        if (!menuOpen) return;
        const update = (): void => {
            const box = boxRef.current;
            if (!box) return;
            useMenuStore
                .getState()
                .setAnchor({
                    x: box.x,
                    y: box.y,
                    width: box.width,
                    edgeY: box.y - (card ? 1 : 0),
                });
        };
        update();
        const timer = setInterval(update, 50);
        return () => clearInterval(timer);
    }, [menuOpen]);

    // A menu that outlives the composer would hang over the next screen.
    useEffect(
        () => () => useMenuStore.getState().clear(instanceId.current),
        [],
    );

    // Pointer handlers for the root-painted menu. Kept in a ref so a click sees
    // the menu that is on screen now, not the one that existed at mount.
    const pickRef = useRef(onPick);
    pickRef.current = onPick;
    useEffect(() => {
        useMenuStore.getState().setHandlers({
            owner: instanceId.current,
            hover: (index) => setSelectedIndex(index),
            pick: (index) => pickRef.current(index),
        });
    }, []);
}
