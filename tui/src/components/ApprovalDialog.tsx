/** Command/tool approval dialog: shows the pending action, approve/reject */
import { useState } from "react";
import { useKeyboard } from "@opentui/react";
import { approveCommand } from "../api/nova-api.ts";
import { approvalCopy } from "../lib/approval-copy.ts";
import {
    type ApprovalPending,
    useApprovalStore,
} from "../stores/approval-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { useToastStore } from "../stores/toast-store.ts";
import { useTheme } from "../context/theme.tsx";

export function ApprovalDialog({ pending }: { pending: ApprovalPending }) {
    const theme = useTheme();
    const { title, block, scope } = approvalCopy(pending);
    const color = pending.dangerous ? theme.feedback.error : theme.feedback.running;
    const queue = useApprovalStore((state) => state.queue);
    const queuedHere = queue.filter(
        (item) => item.sessionId === pending.sessionId,
    );
    // A dangerous command defaults to Reject: Enter on a freshly-shown dialog
    // must not approve it by accident.
    const [focus, setFocus] = useState<"approve" | "reject">(
        pending.dangerous ? "reject" : "approve",
    );

    /** Clear the visible prompt, keeping the tab badge only if another request
     *  for the same session was promoted behind it. */
    function clearPrompt(): void {
        useApprovalStore.getState().setPending(null);
        const head = useApprovalStore.getState().pending;
        const tab = useTabStore
            .getState()
            .tabs.find((item) => item.sessionId === pending.sessionId);
        if (tab) {
            useTabStore
                .getState()
                .setAttention(
                    tab.id,
                    head?.sessionId === pending.sessionId ? "approval" : null,
                );
        }
    }

    useKeyboard((key) => {
        if (pending.dangerous) {
            if (
                key.name === "left" ||
                key.name === "right" ||
                key.name === "tab"
            ) {
                setFocus((current) =>
                    current === "approve" ? "reject" : "approve",
                );
                return;
            }
            if (key.name === "return" || key.name === "enter") {
                if (focus === "approve") void resolve(false);
                else void reject();
                return;
            }
            if (key.name === "n" || key.name === "escape") {
                void reject();
            }
            return;
        }
        if (key.name === "y" || key.name === "return" || key.name === "enter") {
            void resolve(false);
            return;
        }
        if (key.name === "a" && pending.rememberable) {
            void resolve(true);
            return;
        }
        if (key.name === "n" || key.name === "escape") {
            void reject();
        }
    });

    async function resolve(remember: boolean): Promise<void> {
        clearPrompt();
        try {
            await approveCommand({
                sessionId: pending.sessionId,
                requestId: pending.requestId,
                approved: true,
                remember,
            });
        } catch (err) {
            // Surface backend rejections (unknown session/request, session
            // busy) instead of failing silently; the turn stays parked and
            // the user can retry once the conflicting request finishes.
            useToastStore
                .getState()
                .show(
                    `Approve failed: ${err instanceof Error ? err.message : String(err)}`,
                    4000,
                );
        }
    }

    async function reject(): Promise<void> {
        clearPrompt();
        try {
            await approveCommand({
                sessionId: pending.sessionId,
                requestId: pending.requestId,
                approved: false,
            });
        } catch (err) {
            useToastStore
                .getState()
                .show(
                    `Reject failed: ${err instanceof Error ? err.message : String(err)}`,
                    4000,
                );
        }
    }

    return (
        <box
            flexDirection="column"
            flexShrink={0}
            paddingX={2}
            paddingY={1}
            gap={0}
            border={["top", "bottom"]}
            borderStyle="single"
            borderColor={color}
            backgroundColor={theme.background.base}
        >
            <box flexDirection="row" justifyContent="space-between" gap={2}>
                <text fg={color}>{title}</text>
                {queuedHere.length > 0 ? (
                    <text fg={theme.text.muted} flexShrink={0}>
                        {`1 of ${queuedHere.length + 1} waiting`}
                    </text>
                ) : null}
            </box>
            {pending.description &&
            pending.description !== pending.command ? (
                <text fg={theme.text.faint} content={pending.description} />
            ) : null}
            {block ? <text fg={theme.text.base} content={block} /> : null}
            {scope ? <text fg={theme.text.muted} content={scope} /> : null}
            {pending.dangerous ? (
                <>
                    <box flexDirection="row" gap={2}>
                        <text
                            fg={
                                focus === "approve"
                                    ? theme.feedback.error
                                    : theme.text.muted
                            }
                        >
                            {`${focus === "approve" ? "▸" : " "} [enter] Approve`}
                        </text>
                        <text
                            fg={
                                focus === "reject"
                                    ? theme.feedback.success
                                    : theme.text.muted
                            }
                        >
                            {`${focus === "reject" ? "▸" : " "} [enter] Reject`}
                        </text>
                    </box>
                    <text
                        fg={theme.text.muted}
                        content="←/→ select · enter confirm · esc reject"
                    />
                </>
            ) : (
                <box flexDirection="row" gap={2}>
                    <text fg={theme.text.muted} content="[y] Approve" />
                    {pending.rememberable ? (
                        <text
                            fg={theme.text.muted}
                            content="[a] Approve & Remember"
                        />
                    ) : null}
                    <text fg={theme.text.muted} content="[n] Reject" />
                </box>
            )}
            {queuedHere.length > 0 ? (
                <box flexDirection="column" marginTop={1}>
                    <text
                        fg={theme.text.muted}
                        content="Waiting behind this:"
                    />
                    {queuedHere.slice(0, 2).map((item) => {
                        const detail =
                            item.command ||
                            item.description ||
                            approvalCopy(item).title;
                        const prefix = item.toolName
                            ? `${item.toolName}: `
                            : "";
                        return (
                            <text
                                key={item.requestId}
                                fg={theme.text.muted}
                                wrapMode="none"
                                truncate
                                content={`  · ${prefix}${detail}`}
                            />
                        );
                    })}
                    {queuedHere.length > 2 ? (
                        <text
                            fg={theme.text.faint}
                            content={`  … +${queuedHere.length - 2} more`}
                        />
                    ) : null}
                </box>
            ) : null}
        </box>
    );
}
