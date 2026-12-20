/** Slash-command and `@` mention completion for the composer textarea. */
import { SyntaxStyle, type TextareaRenderable } from "@opentui/core";
import {
    useEffect,
    useRef,
    useState,
    type Dispatch,
    type RefObject,
    type SetStateAction,
} from "react";
import { listAgents } from "../../api/nova-api.ts";
import type { NovaAgentRecord } from "../../api/types.ts";
import {
    matchCommands,
    type CommandSpec,
} from "../../commands.ts";
import { useTheme } from "../../context/theme.tsx";
import { useRenderer } from "@opentui/react";
import { activeMention, completeMentions } from "../../lib/file-completion.ts";
import {
    buildMentionCandidates,
    mentionText,
    selectableSubagents,
    type MentionCandidate,
} from "../../lib/mentions.ts";
import { WORKSPACE_DIR } from "../../workspace.ts";

const TEXTAREA_MIN_HEIGHT = 1;
const TEXTAREA_MAX_HEIGHT = 12;

export type ComposerSuggestions = {
    suggestions: CommandSpec[];
    mentions: MentionCandidate[];
    subagents: NovaAgentRecord[];
    selectedIndex: number;
    textareaHeight: number;
    mentionStyle: SyntaxStyle | null;
    setSuggestions: Dispatch<SetStateAction<CommandSpec[]>>;
    setMentions: Dispatch<SetStateAction<MentionCandidate[]>>;
    setSelectedIndex: Dispatch<SetStateAction<number>>;
    refreshSuggestions: (value: string) => void;
    acceptMention: (
        item: MentionCandidate,
        expectedQuery?: string | null,
    ) => boolean;
    /** Clear both menus, the selection, and the textarea height. */
    resetMenus: () => void;
};

/**
 * Owns the two suggestion menus (`/` commands and `@` paths/agents) and the
 * textarea height derived from its line count.
 */
export function useComposerSuggestions({
    textareaRef,
    activeAgentKey,
}: {
    textareaRef: RefObject<TextareaRenderable | null>;
    activeAgentKey: string;
}): ComposerSuggestions {
    const theme = useTheme();
    const renderer = useRenderer();
    const [suggestions, setSuggestions] = useState<CommandSpec[]>([]);
    const [mentions, setMentions] = useState<MentionCandidate[]>([]);
    // Sub-agents are re-read when the active agent changes: the roster is that
    // agent's children, not the whole catalog.
    const [subagents, setSubagents] = useState<NovaAgentRecord[]>([]);
    // Which `@token` the current candidates belong to. The listing is async, so
    // a stale list must never be applied to a token the user has since edited.
    const [mentionQuery, setMentionQuery] = useState<string | null>(null);
    // The catalog can change while this component stays mounted (a sub-agent was
    // just created), so it is re-read when the menu opens rather than once.
    const mentionMenuOpen = useRef(false);
    const [selectedIndex, setSelectedIndex] = useState(0);
    const [textareaHeight, setTextareaHeight] = useState(TEXTAREA_MIN_HEIGHT);
    const mentionType = useRef<number | null>(null);
    const mentionStyleId = useRef<number | null>(null);
    const [mentionStyle, setMentionStyle] = useState<SyntaxStyle | null>(null);
    const mentionSeq = useRef(0);

    function applyAgentCatalog(agents: NovaAgentRecord[]): void {
        // The active agent decides whose children may be delegated to;
        // hardcoding "main" offered the wrong roster after a switch.
        setSubagents(selectableSubagents(agents, activeAgentKey));
    }

    function loadAgentCatalog(): void {
        void listAgents()
            .then(applyAgentCatalog)
            .catch(() => {
                // An empty catalog only costs the agent suggestions; the file
                // half of the menu still works.
            });
    }

    // One syntax style for accepted mentions: the textarea needs it at
    // construction, and the id is what an extmark paints with.
    useEffect(() => {
        try {
            const style = SyntaxStyle.create(renderer.nativeScene);
            mentionStyleId.current = style.registerStyle("nova.mention", {
                fg: theme.feedback.running,
            });
            setMentionStyle(style);
        } catch {
            // Without a renderer the style cannot be created; mentions still work.
        }
    }, [theme.feedback.running, renderer]);

    useEffect(() => {
        let cancelled = false;
        void listAgents()
            .then((agents) => {
                if (!cancelled) applyAgentCatalog(agents);
            })
            .catch(() => {
                // Same trade-off as loadAgentCatalog.
            });
        return () => {
            cancelled = true;
        };
    }, [activeAgentKey]);

    /** List `@` candidates for the token at the end of *value*. */
    async function refreshMentions(value: string): Promise<void> {
        const token = activeMention(value);
        if (!token) {
            mentionMenuOpen.current = false;
            setMentions([]);
            setMentionQuery(null);
            return;
        }
        if (!mentionMenuOpen.current) {
            mentionMenuOpen.current = true;
            loadAgentCatalog();
        }
        // The listing is async, so a slower older request must not overwrite the
        // answer for what is now in the composer.
        const seq = ++mentionSeq.current;
        // Agents need no disk read: publish them synchronously so an Enter
        // pressed before the readdir returns cannot see the previous query's
        // menu. Path queries keep the old menu until the listing lands.
        if (!token.query.includes("/")) {
            const sync = buildMentionCandidates(subagents, [], token.query);
            if (sync.length > 0) {
                setMentions(sync);
                setMentionQuery(token.query);
                setSelectedIndex(0);
            }
        }
        const paths = await completeMentions(token.query, WORKSPACE_DIR);
        if (seq !== mentionSeq.current) return;
        setMentions(buildMentionCandidates(subagents, paths, token.query));
        setMentionQuery(token.query);
        setSelectedIndex(0);
    }

    function refreshSuggestions(value: string): void {
        if (value.trim().startsWith("/")) {
            const items = matchCommands(value);
            setSuggestions(items);
            setMentions([]);
            setSelectedIndex(0);
        } else {
            setSuggestions([]);
            void refreshMentions(value);
        }
        const ta = textareaRef.current;
        if (ta) {
            const lines = ta.lineCount ?? 1;
            setTextareaHeight((prev) => {
                const next = Math.min(
                    TEXTAREA_MAX_HEIGHT,
                    Math.max(TEXTAREA_MIN_HEIGHT, lines),
                );
                return next === prev ? prev : next;
            });
        }
    }

    /** Make an accepted mention one unit: coloured, and removed by one backspace.
     *
     *  Virtual, like the attachment chips, is what makes the deletion wrapper
     *  swallow the whole span instead of one character. Styling is best-effort —
     *  a reference that is not yellow is still usable, so a failure here must not
     *  throw away the completion. */
    function markMention(start: number, text: string): void {
        const input = textareaRef.current;
        if (!input) return;
        try {
            if (mentionType.current === null) {
                mentionType.current = input.extmarks.registerType("mention");
            }
            input.extmarks.create({
                start,
                // Includes the trailing space, so deleting the mention does not
                // leave a stray separator behind.
                end: start + text.length,
                virtual: true,
                typeId: mentionType.current,
                styleId: mentionStyleId.current ?? undefined,
            });
        } catch {
            // Styling is a nicety; the text already landed.
        }
    }

    /** Replace the active `@` token with the chosen agent or path.
     *
     *  Returns false when the text no longer matches the menu it came from — the
     *  caller must then fall through instead of swallowing the keypress. */
    function acceptMention(
        item: MentionCandidate,
        expectedQuery: string | null = mentionQuery,
    ): boolean {
        const input = textareaRef.current;
        const value = input?.plainText ?? "";
        const token = activeMention(value);
        if (!input || !token || token.query !== expectedQuery) {
            setMentions([]);
            setMentionQuery(null);
            return false;
        }
        const text = mentionText(item);
        const next = `${value.slice(0, token.start)}${text}${value.slice(token.start + 1 + token.query.length)}`;
        input.setText(next);
        input.cursorOffset = next.length;
        // A directory is a half-typed path — the user keeps appending to it, so
        // only a finished reference becomes one delete-able unit.
        if (item.kind !== "dir") {
            markMention(token.start, text);
        }
        refreshSuggestions(next);
        return true;
    }

    function resetMenus(): void {
        // Invalidate in-flight mention listings so a stale result cannot reopen
        // the menu after the composer was cleared or switched tabs.
        mentionSeq.current += 1;
        mentionMenuOpen.current = false;
        setMentionQuery(null);
        setSuggestions([]);
        setMentions([]);
        setSelectedIndex(0);
        setTextareaHeight(TEXTAREA_MIN_HEIGHT);
    }

    return {
        suggestions,
        mentions,
        subagents,
        selectedIndex,
        textareaHeight,
        mentionStyle,
        setSuggestions,
        setMentions,
        setSelectedIndex,
        refreshSuggestions,
        acceptMention,
        resetMenus,
    };
}
