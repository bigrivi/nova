"use client";

import { Check, Shield } from "lucide-react";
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
} from "@/stores/permission-store";

/**
 * Composer pill for the per-turn permission mode.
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

    const label = t(`permission.mode.${mode}`);

    return (
        <DropdownMenu>
            <DropdownMenuTrigger asChild>
                <button
                    type="button"
                    aria-label={label}
                    title={label}
                    className="inline-flex h-auto items-center gap-1.5 rounded-md border-0 bg-transparent px-[7px] py-[2px] text-[12.5px] font-medium text-muted-foreground shadow-none transition-colors hover:bg-muted/60 hover:text-primary focus:bg-accent/60 focus:text-primary focus-visible:outline-none [&_svg]:size-3"
                >
                    <Shield
                        aria-hidden
                        className="block size-3 shrink-0 opacity-60"
                    />
                    <span className="truncate">{label}</span>
                </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-72">
                {PERMISSION_MODES.map((item) => (
                    <DropdownMenuItem
                        key={item}
                        onSelect={() => setMode(item)}
                        className="items-start"
                    >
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
                ))}
                <DropdownMenuSeparator />
                <div className="px-2.5 py-1.5 text-xs text-muted-foreground">
                    {t("permission.mode.effectiveNext")}
                </div>
            </DropdownMenuContent>
        </DropdownMenu>
    );
}
