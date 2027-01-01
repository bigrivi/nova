"use client";

import { useTranslation } from "react-i18next";

import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { useSendShortcut } from "@/lib/ui-prefs";

interface ShortcutRow {
    keys: string;
    labelKey: string;
}

/** Read-only cheat sheet for the global and composer keys. */
export function ShortcutsHelpDialog({
    onOpenChange,
}: {
    onOpenChange: (open: boolean) => void;
}) {
    const { t } = useTranslation();
    const { value: sendShortcut } = useSendShortcut();

    const groups: Array<{ titleKey: string; rows: ShortcutRow[] }> = [
        {
            titleKey: "shortcuts.group.general",
            rows: [
                {
                    keys: "⌘K / Ctrl+K",
                    labelKey: "shortcuts.item.palette",
                },
                {
                    keys: "⌘N / Ctrl+N",
                    labelKey: "shortcuts.item.newChat",
                },
                {
                    keys: "⌘, / Ctrl+,",
                    labelKey: "shortcuts.item.settings",
                },
                { keys: "?", labelKey: "shortcuts.item.help" },
            ],
        },
        {
            titleKey: "shortcuts.group.composer",
            rows: [
                {
                    keys:
                        sendShortcut === "mod-enter"
                            ? "⌘Enter / Ctrl+Enter"
                            : "Enter",
                    labelKey: "shortcuts.item.send",
                },
                {
                    keys:
                        sendShortcut === "mod-enter" ? "Enter" : "Shift+Enter",
                    labelKey: "shortcuts.item.newline",
                },
                { keys: "Esc", labelKey: "shortcuts.item.cancel" },
            ],
        },
        {
            titleKey: "shortcuts.group.pickers",
            rows: [
                { keys: "↑ / ↓", labelKey: "shortcuts.item.navigate" },
                { keys: "Enter", labelKey: "shortcuts.item.confirm" },
                { keys: "Esc", labelKey: "shortcuts.item.dismiss" },
            ],
        },
    ];

    return (
        <Dialog open onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-md">
                <DialogHeader>
                    <DialogTitle>{t("shortcuts.title")}</DialogTitle>
                    <DialogDescription>
                        {t("shortcuts.description")}
                    </DialogDescription>
                </DialogHeader>
                <div className="flex max-h-[60vh] flex-col gap-4 overflow-y-auto">
                    {groups.map((group) => (
                        <section key={group.titleKey}>
                            <h3 className="pb-1 text-[11px] font-medium uppercase tracking-wide text-weak">
                                {t(group.titleKey)}
                            </h3>
                            <dl className="flex flex-col">
                                {group.rows.map((row) => (
                                    <div
                                        key={row.labelKey}
                                        className="flex items-center justify-between gap-3 py-1.5 text-[13px]"
                                    >
                                        <dt>{t(row.labelKey)}</dt>
                                        <dd>
                                            <kbd className="whitespace-nowrap rounded border border-border px-1.5 py-0.5 font-mono text-[11px] text-weak">
                                                {row.keys}
                                            </kbd>
                                        </dd>
                                    </div>
                                ))}
                            </dl>
                        </section>
                    ))}
                </div>
            </DialogContent>
        </Dialog>
    );
}
