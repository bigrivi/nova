"use client";

import {
    Ban,
    Check,
    ChevronDown,
    CircleHelp,
    PencilLine,
    type LucideIcon,
} from "lucide-react";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { getPermissions } from "@/lib/nova-api";
import {
    PERMISSION_MODES,
    usePermissionStore,
    type PermissionMode,
} from "@/stores/permission-store";

/** One verb per mode: ask first, let edits through, refuse outright. */
const MODE_ICONS: Record<PermissionMode, LucideIcon> = {
    ask: CircleHelp,
    acceptEdits: PencilLine,
    dontAsk: Ban,
};

/**
 * Per-turn permission mode control, at the right end of the composer
 * context strip — it governs the next turn's actions, not the conversation
 * history.
 *
 * Seeded once from `GET /api/permissions` on mount; the store's hydrated
 * guard makes later seeds (remounts, a slow fetch racing a user pick) no-ops.
 * A pick applies from the next message — a running turn already snapshot its
 * mode server-side.
 */
export function PermissionModeSelector() {
    const { t } = useTranslation();
    const mode = usePermissionStore((state) => state.mode);
    const setMode = usePermissionStore((state) => state.setMode);

    useEffect(() => {
        if (usePermissionStore.getState().hydrated) {
            return;
        }
        let cancelled = false;
        void getPermissions().then((seeded) => {
            if (!cancelled) {
                usePermissionStore.getState().seedMode(seeded);
            }
        });
        return () => {
            cancelled = true;
        };
    }, []);

    const permissionLabel = t("permission.label");
    const label = t(`permission.mode.${mode}`);
    const description = t(`permission.mode.${mode}.description`);

    return (
        <DropdownMenu>
            <DropdownMenuTrigger asChild>
                <button
                    type="button"
                    aria-label={`${permissionLabel} · ${label}`}
                    title={`${permissionLabel} · ${label} — ${description}`}
                    className="inline-flex h-auto min-w-0 shrink items-center gap-1.5 rounded-full px-[7px] py-[2px] text-[12.5px] font-medium text-weak-strong transition-colors hover:bg-muted-foreground/15 hover:text-foreground focus:bg-accent/60 focus:text-primary focus-visible:outline-none"
                >
                    <span className="truncate">
                        <span className="text-weak-strong">
                            {permissionLabel} ·
                        </span>{" "}
                        <span className="font-semibold text-foreground">
                            {label}
                        </span>
                    </span>
                    <ChevronDown
                        aria-hidden
                        className="block size-3.5 shrink-0 text-weak-strong"
                    />
                </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" side="top" className="w-72">
                {PERMISSION_MODES.map((item) => {
                    const ItemIcon = MODE_ICONS[item];
                    return (
                        <DropdownMenuItem
                            key={item}
                            onSelect={() => setMode(item)}
                            className="items-start"
                        >
                            <ItemIcon
                                aria-hidden
                                className="mt-[3px] size-4 shrink-0 text-muted-foreground"
                            />
                            <span className="flex min-w-0 flex-col">
                                <span className="font-medium">
                                    {t(`permission.mode.${item}`)}
                                </span>
                                <span className="text-xs text-muted-foreground">
                                    {t(`permission.mode.${item}.description`)}
                                </span>
                            </span>
                            {mode === item ? (
                                <Check
                                    aria-hidden
                                    className="ml-auto mt-[3px] size-4 shrink-0"
                                />
                            ) : null}
                        </DropdownMenuItem>
                    );
                })}
                <DropdownMenuSeparator />
                <div className="px-2.5 py-1.5 text-xs text-muted-foreground">
                    {t("permission.mode.effectiveNext")}
                </div>
            </DropdownMenuContent>
        </DropdownMenu>
    );
}
