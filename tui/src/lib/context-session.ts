/** Show the open session's context usage and its breakdown. */
import { getSessionContext, type NovaSessionContext } from "../api/nova-api.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { formatTokens } from "./status-format.ts";

/** Multi-line summary of a session context payload; absent fields are omitted. */
export function formatContext(ctx: NovaSessionContext): string {
    const lines = [
        `Context ${formatTokens(ctx.used)} / ${formatTokens(ctx.limit)} (${ctx.percent}%)${ctx.model ? ` · ${ctx.model}` : ""}`,
    ];

    if (ctx.distance_to_compaction_tokens != null) {
        lines.push(
            `~${formatTokens(ctx.distance_to_compaction_tokens)} tokens until auto-compact`,
        );
    }

    if (ctx.breakdown) {
        const { breakdown } = ctx;
        let header = `messages ${formatTokens(breakdown.messages_tokens)} · system/tools/memory overhead ${formatTokens(breakdown.prompt_overhead_tokens)}`;
        if (breakdown.image_messages != null && breakdown.image_messages > 0) {
            header += ` · images: ${breakdown.image_messages}`;
        }
        lines.push(header);
        if (breakdown.by_role) {
            const roles = Object.entries(breakdown.by_role).sort(
                (a, b) => b[1].tokens - a[1].tokens,
            );
            for (const [role, { count, tokens }] of roles) {
                lines.push(`  ${role}: ${count} msgs · ${formatTokens(tokens)}`);
            }
        }
    }

    if (ctx.hit_rate != null) {
        const cache =
            ctx.cached_tokens != null && ctx.prompt_tokens != null
                ? ` (${formatTokens(ctx.cached_tokens)}/${formatTokens(ctx.prompt_tokens)})`
                : "";
        lines.push(`cache hit ${ctx.hit_rate}%${cache}`);
    }

    if (ctx.percent >= 80) {
        lines.push("Near limit — run /compact soon");
    } else if (ctx.percent >= 50) {
        lines.push("Over half full — /compact when ready");
    }

    return lines.join("\n");
}

/** Returns the formatted context; throws when the backend refuses. */
export async function contextOpenSession(): Promise<string> {
    const { sessionId } = useChatStore.getState();
    if (!sessionId) return "Nothing to show: no open session";
    return formatContext(await getSessionContext(sessionId));
}
