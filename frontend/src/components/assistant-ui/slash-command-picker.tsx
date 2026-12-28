import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { SlashEntry } from "../../lib/slash-command";

/**
 * The composer's `/` menu. A plain absolutely-positioned panel — the composer
 * box is already `relative`, so no popover layer is warranted.
 */
export function SlashCommandPicker({
    entries,
    activeIndex,
    onActiveIndexChange,
    onSelect,
}: {
    entries: SlashEntry[];
    activeIndex: number;
    onActiveIndexChange: (index: number) => void;
    onSelect: (entry: SlashEntry) => void;
}) {
    const { t } = useTranslation();
    const activeRef = useRef<HTMLDivElement | null>(null);

    useEffect(() => {
        activeRef.current?.scrollIntoView({ block: "nearest" });
    }, [activeIndex]);

    return (
        <div
            role="listbox"
            aria-label={t("composer.slashTitle")}
            className="absolute inset-x-0 bottom-full z-30 mb-1 max-h-60 overflow-y-auto rounded-xl border border-border bg-popover p-1 shadow-md"
        >
            <div className="px-2 py-1 text-[11px] font-medium text-muted-foreground">
                {t("composer.slashTitle")}
            </div>
            {entries.length === 0 ? (
                <div className="px-2 py-1.5 text-xs text-muted-foreground">
                    {t("composer.slashEmpty")}
                </div>
            ) : (
                entries.map((entry, index) => (
                    <div
                        key={`${entry.kind}:${entry.key}`}
                        ref={index === activeIndex ? activeRef : undefined}
                        role="option"
                        aria-selected={index === activeIndex}
                        onMouseDown={(event) => event.preventDefault()}
                        onMouseEnter={() => onActiveIndexChange(index)}
                        onClick={() => onSelect(entry)}
                        className={`flex cursor-pointer items-start gap-2 rounded-lg px-2 py-1.5 text-left ${
                            index === activeIndex ? "bg-accent" : ""
                        }`}
                    >
                        <span className="flex min-w-0 flex-col">
                            <span className="truncate text-sm font-medium">
                                {`/${entry.token}`}
                                <span className="ml-2 text-[11px] font-normal text-muted-foreground">
                                    {entry.kind === "skill"
                                        ? t("composer.slashSkill")
                                        : entry.kind === "builtin"
                                          ? t("composer.slashBuiltin")
                                          : t("composer.slashCommand")}
                                </span>
                            </span>
                            <span className="truncate text-xs text-muted-foreground">
                                {entry.kind === "builtin"
                                    ? t(`composer.slashBuiltin.${entry.key}`, {
                                          defaultValue:
                                              entry.description || entry.name,
                                      })
                                    : entry.description || entry.name}
                            </span>
                        </span>
                    </div>
                ))
            )}
        </div>
    );
}
