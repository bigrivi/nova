"use client";

import { MessageCircleIcon, SearchIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogTitle,
} from "@/components/ui/dialog";
import {
    filterCommandItems,
    isPaletteShortcut,
    mergeSessionSearch,
    OPEN_COMMAND_PALETTE_EVENT,
    type PaletteItem,
} from "@/lib/command-palette";
import { searchSessions, type SessionSearchHit } from "@/lib/nova-api";
import { cn } from "@/lib/utils";
import type { SettingsSectionId } from "@/stores/settings-store";
import type { NovaProject } from "@/types/nova";

import { dateBucket } from "./sidebar/sidebar-model";

export interface CommandPaletteProps {
    threads: ReadonlyArray<{
        id: string;
        title: string;
        updated_at?: number;
        project_id?: string | null;
    }>;
    projects?: readonly NovaProject[];
    onSelectThread: (threadId: string) => void;
    onNewThread: () => void;
    onOpenSettings: (section: SettingsSectionId) => void;
    onToggleTheme: () => void;
    onOpenShortcuts: () => void;
    /** Focus the composer; also used to return focus after Esc-close. */
    onFocusComposer: () => void;
    /** Mount with the dialog open so the shell can lazy-load it on first shortcut. */
    initialOpen?: boolean;
}

type PaletteEntry = PaletteItem & { run: () => void; meta?: string };

/** Session id of a `session:<id>` palette entry, or null for actions. */
function sessionKeyOf(entry: PaletteEntry): string | null {
    return entry.id.startsWith("session:")
        ? entry.id.slice("session:".length)
        : null;
}

interface PaletteActionDef {
    id: string;
    labelKey: string;
    keywords?: string;
    section?: SettingsSectionId;
}

/**
 * Cmd/Ctrl+K palette: fuzzy-search sessions and jump to the common actions.
 * The sidebar search button opens it via OPEN_COMMAND_PALETTE_EVENT.
 */
export function CommandPalette({ initialOpen = false, ...props }: CommandPaletteProps) {
    const { t } = useTranslation();
    const [open, setOpen] = useState(initialOpen);
    const [query, setQuery] = useState("");
    const [activeIndex, setActiveIndex] = useState(0);
    const [searchState, setSearchState] = useState<{
        q: string;
        hits: SessionSearchHit[];
    } | null>(null);
    const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
    const openRef = useRef(false);
    openRef.current = open;
    // Callbacks are fresh closures each shell render; always dispatch to the
    // latest ones so a stale `selectThread` never sees an old current thread.
    const latest = useRef(props);
    latest.current = props;

    useEffect(() => {
        const onKey = (event: globalThis.KeyboardEvent) => {
            if (!isPaletteShortcut(event)) return;
            event.preventDefault();
            event.stopPropagation();
            const next = !openRef.current;
            setOpen(next);
            if (!next) latest.current.onFocusComposer();
        };
        window.addEventListener("keydown", onKey, true);
        return () => window.removeEventListener("keydown", onKey, true);
    }, []);

    useEffect(() => {
        const onOpen = () => setOpen(true);
        window.addEventListener(OPEN_COMMAND_PALETTE_EVENT, onOpen);
        return () => window.removeEventListener(OPEN_COMMAND_PALETTE_EVENT, onOpen);
    }, []);

    useEffect(() => {
        if (open) {
            setQuery("");
            setActiveIndex(0);
            setSearchState(null);
        }
    }, [open]);

    // Full-text session search: debounced, only for queries of 2+ chars,
    // stale responses (q no longer current) are dropped.
    useEffect(() => {
        const trimmed = query.trim();
        if (!open || trimmed.length < 2) {
            setSearchState(null);
            return;
        }
        let cancelled = false;
        const timer = setTimeout(() => {
            void searchSessions(trimmed)
                .then((hits) => {
                    if (!cancelled) setSearchState({ q: trimmed, hits });
                })
                .catch(() => {
                    if (!cancelled) setSearchState({ q: trimmed, hits: [] });
                });
        }, 250);
        return () => {
            cancelled = true;
            clearTimeout(timer);
        };
    }, [open, query]);

    const items = useMemo<PaletteEntry[]>(() => {
        const settings: PaletteActionDef[] = [
            { id: "settings-memory", labelKey: "settings.section.memory", keywords: "memory 记忆", section: "memory" },
            { id: "settings-models", labelKey: "settings.section.models", keywords: "model 模型", section: "models" },
            { id: "settings-agents", labelKey: "settings.section.agents", keywords: "agent 智能体", section: "agents" },
            { id: "settings-mcp", labelKey: "settings.section.mcp", keywords: "mcp 插件", section: "mcp" },
            { id: "settings-schedules", labelKey: "settings.section.schedules", keywords: "schedules loops cron 定时 循环", section: "schedules" },
            { id: "settings-general", labelKey: "settings.section.general", keywords: "settings 设置", section: "general" },
        ];
        const actions: PaletteEntry[] = [
            {
                id: "new-session",
                label: t("commandPalette.newSession"),
                keywords: "new chat session 新建 会话",
                group: "actions",
                run: () => latest.current.onNewThread(),
            },
            ...settings.map<PaletteEntry>((def) => ({
                id: def.id,
                label: t(def.labelKey),
                keywords: def.keywords,
                group: "actions",
                run: () => latest.current.onOpenSettings(def.section!),
            })),
            {
                id: "toggle-theme",
                label: t("commandPalette.toggleTheme"),
                keywords: "theme dark light appearance 主题 深色 浅色",
                group: "actions",
                run: () => latest.current.onToggleTheme(),
            },
            {
                id: "focus-composer",
                label: t("commandPalette.focusComposer"),
                keywords: "focus composer input 输入框 聚焦",
                group: "actions",
                run: () => latest.current.onFocusComposer(),
            },
            {
                id: "keyboard-shortcuts",
                label: t("commandPalette.shortcutsHelp"),
                keywords: "shortcuts keys help 快捷键 帮助",
                group: "actions",
                run: () => latest.current.onOpenShortcuts(),
            },
        ];
        const projectById = new Map(
            (props.projects ?? []).map((project) => [project.id, project]),
        );
        const sessions: PaletteEntry[] = props.threads.map((thread) => {
            const project = thread.project_id
                ? projectById.get(thread.project_id)
                : undefined;
            const meta =
                project?.name ??
                (thread.updated_at != null
                    ? t(`sidebar.date.${dateBucket(thread.updated_at)}`)
                    : undefined);
            return {
                id: `session:${thread.id}`,
                label: thread.title,
                keywords: [thread.id, project?.name]
                    .filter(Boolean)
                    .join(" "),
                group: "sessions" as const,
                meta,
                run: () => latest.current.onSelectThread(thread.id),
            };
        });
        return [...actions, ...sessions];
    }, [props.threads, props.projects, t]);

    const results = useMemo(() => {
        const local = filterCommandItems(items, query);
        if (!searchState || searchState.q !== query.trim()) return local;
        const titleById = new Map(props.threads.map((t) => [t.id, t.title]));
        const backend: PaletteEntry[] = searchState.hits.map((hit) => ({
            id: `session:${hit.session_id}`,
            label: hit.title ?? titleById.get(hit.session_id) ?? hit.session_id,
            keywords: hit.session_id,
            group: "sessions" as const,
            meta: hit.snippet || undefined,
            run: () => latest.current.onSelectThread(hit.session_id),
        }));
        return mergeSessionSearch(local, backend, sessionKeyOf);
    }, [items, query, searchState, props.threads]);
    const clampedActive =
        results.length === 0 ? 0 : Math.min(activeIndex, results.length - 1);

    useEffect(() => {
        itemRefs.current[clampedActive]?.scrollIntoView?.({
            block: "nearest",
        });
    }, [clampedActive, open]);

    function closeAndRun(run: () => void): void {
        setOpen(false);
        run();
    }

    function handleOpenChange(next: boolean): void {
        setOpen(next);
        if (!next) latest.current.onFocusComposer();
    }

    function handleInputKeyDown(
        event: React.KeyboardEvent<HTMLInputElement>,
    ): void {
        if (event.key === "ArrowDown") {
            event.preventDefault();
            if (results.length > 0) {
                setActiveIndex((i) => (i + 1) % results.length);
            }
        } else if (event.key === "ArrowUp") {
            event.preventDefault();
            if (results.length > 0) {
                setActiveIndex(
                    (i) => (i - 1 + results.length) % results.length,
                );
            }
        } else if (event.key === "Enter") {
            const item = results[clampedActive];
            if (item) {
                event.preventDefault();
                closeAndRun(item.run);
            }
        }
    }

    const groupLabels: Record<PaletteItem["group"], string> = {
        actions: t("commandPalette.actions"),
        sessions: t("commandPalette.sessions"),
    };

    return (
        <Dialog open={open} onOpenChange={handleOpenChange}>
            <DialogContent
                showCloseButton={false}
                className="top-[12%] translate-y-0 gap-0 overflow-hidden p-0 sm:max-w-xl"
                onCloseAutoFocus={(event) => event.preventDefault()}
            >
                <DialogTitle className="sr-only">
                    {t("commandPalette.title")}
                </DialogTitle>
                <DialogDescription className="sr-only">
                    {t("commandPalette.title")}
                </DialogDescription>
                <div className="flex items-center gap-2.5 border-b border-border px-4 py-3.5">
                    <SearchIcon className="size-[17px] shrink-0 text-weak" />
                    <input
                        autoFocus
                        value={query}
                        onChange={(event) => {
                            setQuery(event.target.value);
                            setActiveIndex(0);
                        }}
                        onKeyDown={handleInputKeyDown}
                        placeholder={t("commandPalette.placeholder")}
                        aria-label={t("commandPalette.title")}
                        className="min-w-0 flex-1 bg-transparent text-[15px] outline-none"
                    />
                    <kbd className="rounded border border-border px-1.5 py-0.5 font-mono text-[11px] text-weak">
                        Esc
                    </kbd>
                </div>
                <div className="max-h-[50vh] overflow-y-auto p-1.5">
                    {results.length === 0 ? (
                        <div className="px-4 py-6 text-center text-[13px] text-weak">
                            {t("commandPalette.empty")}
                        </div>
                    ) : (
                        (["actions", "sessions"] as const).map((group) => {
                            const groupItems = results.filter(
                                (item) => item.group === group,
                            );
                            if (groupItems.length === 0) return null;
                            return (
                                <div key={group}>
                                    <div className="px-2.5 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wide text-weak">
                                        {groupLabels[group]}
                                    </div>
                                    {groupItems.map((item) => {
                                        const index = results.indexOf(item);
                                        const isActive =
                                            index === clampedActive;
                                        return (
                                            <button
                                                key={item.id}
                                                ref={(node) => {
                                                    itemRefs.current[index] =
                                                        node;
                                                }}
                                                type="button"
                                                onMouseEnter={() =>
                                                    setActiveIndex(index)
                                                }
                                                onClick={() =>
                                                    closeAndRun(item.run)
                                                }
                                                className={cn(
                                                    "flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[13.5px]",
                                                    isActive
                                                        ? "bg-muted/70 text-foreground"
                                                        : "text-foreground",
                                                )}
                                            >
                                                {item.group === "sessions" ? (
                                                    <MessageCircleIcon className="size-4 shrink-0 text-weak" />
                                                ) : null}
                                                <span className="min-w-0 flex-1 truncate">
                                                    {item.label}
                                                </span>
                                                {item.meta ? (
                                                    <span className="max-w-[45%] truncate text-[11px] text-weak">
                                                        {item.meta}
                                                    </span>
                                                ) : null}
                                            </button>
                                        );
                                    })}
                                </div>
                            );
                        })
                    )}
                </div>
            </DialogContent>
        </Dialog>
    );
}
