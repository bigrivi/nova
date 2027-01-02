"use client";

import { GUI_RIGHT_PANEL_SLOT } from "@nova/gui-sdk";
import {
    CheckCircle2Icon,
    Loader2Icon,
    XCircleIcon,
} from "lucide-react";
import {
    Component,
    type ReactNode,
    useEffect,
    useMemo,
    useState,
} from "react";
import { useTranslation } from "react-i18next";

import { MarkdownBody } from "@/components/assistant-ui/markdown-text";
import { fetchPluginContributions } from "@/lib/nova-api";
import {
    disposeAllGuiCodeEntrypoints,
    disposeCodePanel,
    getCodePanels,
    loadGuiCodeEntrypoints,
    subscribeCodePanels,
    type RegisteredCodePanel,
} from "@/lib/plugin-code-loader";
import {
    usePluginContributionData,
    type PluginContributionDataState,
} from "@/lib/plugin-data";
import { useBackgroundTaskStore } from "@/stores/background-task-store";
import { useConversationStore } from "@/stores/conversation-store";
import { usePluginFrameStore } from "@/stores/plugin-frame-store";
import type {
    NovaBackgroundTask,
    NovaBackgroundTaskStatus,
    NovaPluginContribution,
    NovaPluginContributionAction,
} from "@/types/nova";

const KNOWN_STATUSES = new Set<string>([
    "queued",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "timed_out",
    "interrupted",
]);

/** Right-column slots: logical "side-panel" and the legacy GUI slot. */
const SIDE_PANEL_SLOTS = new Set<string>(["side-panel", GUI_RIGHT_PANEL_SLOT]);
const KNOWN_KINDS = new Set<string>([
    "task-board",
    "list",
    "key-value",
    "markdown",
]);

function stringField(
    record: Record<string, unknown> | undefined,
    key: string,
): string {
    const value = record?.[key];
    return typeof value === "string" ? value.trim() : "";
}

function humanizedLabel(label: string): string {
    return label.replace(/^(lane|delegate):\s*/i, "").trim();
}

function taskTitle(task: NovaBackgroundTask): string {
    const metadataTitle =
        stringField(task.metadata, "task_title") ||
        stringField(task.metadata, "description");
    return (
        metadataTitle ||
        humanizedLabel(stringField(task.metadata, "label")) ||
        humanizedLabel(task.label) ||
        stringField(task.metadata, "target") ||
        task.task_id
    );
}

function taskTarget(task: NovaBackgroundTask, title: string): string {
    const target = stringField(task.metadata, "target");
    return target && target !== title ? target : "";
}

function StatusIcon({ status }: { status: NovaBackgroundTaskStatus }) {
    if (status === "queued" || status === "running") {
        return (
            <Loader2Icon
                className="size-4 shrink-0 animate-spin text-sky-500 motion-reduce:animate-none"
                aria-hidden="true"
            />
        );
    }
    if (status === "succeeded") {
        return (
            <CheckCircle2Icon
                className="size-4 shrink-0 text-emerald-500"
                aria-hidden="true"
            />
        );
    }
    return (
        <XCircleIcon
            className="size-4 shrink-0 text-danger"
            aria-hidden="true"
        />
    );
}

function TaskBoard({ tasks }: { tasks: NovaBackgroundTask[] }) {
    const { t } = useTranslation();
    return (
        <section
            data-slot="plugin-task-board"
            className="rounded-lg border border-border bg-card p-3 shadow-[0_1px_2px_rgba(20,20,18,0.04),0_8px_20px_rgba(20,20,18,0.05)]"
        >
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {t("tasks.backgroundTitle")}
            </h3>
            <ul className="mt-2 space-y-2">
                {tasks.map((task) => {
                    const title = taskTitle(task);
                    const target = taskTarget(task, title);
                    const statusLabel = KNOWN_STATUSES.has(task.status)
                        ? t(`tasks.status.${task.status}`)
                        : task.status;
                    return (
                        <li
                            key={task.task_id}
                            data-task-id={task.task_id}
                            className="flex flex-col gap-1 text-sm"
                        >
                            <span className="flex min-w-0 items-start gap-2">
                                <StatusIcon status={task.status} />
                                <span className="min-w-0 break-words font-medium leading-snug">
                                    {title}
                                </span>
                            </span>
                            <span className="flex items-center gap-2 pl-6">
                                <span
                                    data-status={task.status}
                                    className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground"
                                >
                                    {statusLabel}
                                </span>
                                {target ? (
                                    <span className="truncate text-xs text-muted-foreground">
                                        {target}
                                    </span>
                                ) : null}
                            </span>
                        </li>
                    );
                })}
            </ul>
        </section>
    );
}

/** Escape angle brackets so raw HTML never becomes markup (as in the TUI). */
function escapeHtmlAngles(text: string): string {
    return text.replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function isRecord(value: unknown): value is Record<string, unknown> {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function textValue(item: Record<string, unknown>, ...keys: string[]): string {
    for (const key of keys) {
        const value = item[key];
        if (typeof value === "string" && value) return value;
        if (typeof value === "number" || typeof value === "boolean") {
            return String(value);
        }
    }
    return "";
}

function parseListItems(payload: unknown): Record<string, unknown>[] {
    if (!isRecord(payload) || !Array.isArray(payload.items)) return [];
    return payload.items.filter(isRecord);
}

function parseKeyValueEntries(
    payload: unknown,
): Array<{ key: string; value: string }> {
    if (!isRecord(payload) || !Array.isArray(payload.entries)) return [];
    const entries: Array<{ key: string; value: string }> = [];
    for (const entry of payload.entries) {
        if (!isRecord(entry) || typeof entry.key !== "string") continue;
        const value = entry.value;
        entries.push({
            key: entry.key,
            value:
                typeof value === "string"
                    ? value
                    : value === null || value === undefined
                      ? ""
                      : typeof value === "object"
                        ? JSON.stringify(value)
                        : String(value),
        });
    }
    return entries;
}

function parseMarkdownText(payload: unknown): string {
    return isRecord(payload) && typeof payload.text === "string"
        ? payload.text
        : "";
}

function validActions(
    descriptor: NovaPluginContribution,
): NovaPluginContributionAction[] {
    if (!Array.isArray(descriptor.actions)) return [];
    return descriptor.actions.filter(
        (action) =>
            isRecord(action) &&
            typeof action.id === "string" &&
            action.id !== "" &&
            typeof action.label === "string" &&
            action.label !== "" &&
            typeof action.route === "string" &&
            action.route !== "" &&
            typeof action.method === "string" &&
            action.method !== "",
    );
}

function panelTitle(descriptor: NovaPluginContribution): string {
    return stringField(descriptor.props, "title") || descriptor.id;
}

/** One broken panel must not take its siblings down with it. */
class PluginPanelErrorBoundary extends Component<
    { fallbackLabel: string; children: ReactNode },
    { failed: boolean }
> {
    state = { failed: false };

    static getDerivedStateFromError(): { failed: boolean } {
        return { failed: true };
    }

    componentDidCatch(error: unknown): void {
        console.error("plugin panel failed to render", error);
    }

    render(): ReactNode {
        if (this.state.failed) {
            return (
                <section
                    data-slot="plugin-panel-error"
                    className="rounded-lg border border-border bg-card p-3 text-sm text-muted-foreground"
                >
                    {this.props.fallbackLabel}
                </section>
            );
        }
        return this.props.children;
    }
}

function PanelShell({
    descriptor,
    children,
}: {
    descriptor: NovaPluginContribution;
    children: ReactNode;
}) {
    return (
        <section
            data-slot={`plugin-${descriptor.kind}`}
            data-plugin={descriptor.plugin}
            data-plugin-id={descriptor.id}
            className="rounded-lg border border-border bg-card p-3 shadow-[0_1px_2px_rgba(20,20,18,0.04),0_8px_20px_rgba(20,20,18,0.05)]"
        >
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                {panelTitle(descriptor)}
            </h3>
            <div className="mt-2">{children}</div>
        </section>
    );
}

function DataStateView({
    state,
    actionError,
    children,
}: {
    state: PluginContributionDataState;
    actionError: string | null;
    children: ReactNode;
}) {
    const { t } = useTranslation();
    if (state.status === "loading") {
        return (
            <p className="text-sm text-muted-foreground">
                {t("plugins.loading")}
            </p>
        );
    }
    if (state.status === "error") {
        return (
            <div className="text-sm">
                <p className="text-danger">
                    {t("plugins.failedToLoad")}
                    {state.error ? `: ${state.error}` : ""}
                </p>
                <button
                    type="button"
                    onClick={() => state.refetch()}
                    className="mt-2 rounded-md border border-border px-2 py-1 text-xs hover:bg-muted"
                >
                    {t("plugins.retry")}
                </button>
            </div>
        );
    }
    return (
        <>
            {actionError ? (
                <p className="mb-2 text-sm text-danger">{actionError}</p>
            ) : null}
            {children}
        </>
    );
}

function PanelActions({
    actions,
    busyId,
    onRun,
}: {
    actions: NovaPluginContributionAction[];
    busyId: string | null;
    onRun: (action: NovaPluginContributionAction) => void;
}) {
    if (actions.length === 0) return null;
    return (
        <div className="mt-2 flex flex-wrap gap-2">
            {actions.map((action) => (
                <button
                    key={action.id}
                    type="button"
                    disabled={busyId !== null}
                    onClick={() => onRun(action)}
                    className="rounded-md border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                >
                    {action.label}
                </button>
            ))}
        </div>
    );
}

function useRunAction(state: PluginContributionDataState) {
    const [busyId, setBusyId] = useState<string | null>(null);
    const [actionError, setActionError] = useState<string | null>(null);
    const run = (
        action: NovaPluginContributionAction,
        item?: Record<string, unknown>,
    ) => {
        if (busyId !== null) return;
        setBusyId(action.id);
        setActionError(null);
        void state
            .runAction(action, item)
            .catch((err: unknown) => {
                setActionError(
                    err instanceof Error ? err.message : String(err),
                );
            })
            .finally(() => setBusyId(null));
    };
    return { busyId, actionError, run };
}

function ListPanel({
    descriptor,
    sessionId,
}: {
    descriptor: NovaPluginContribution;
    sessionId: string | null;
}) {
    const { t } = useTranslation();
    const state = usePluginContributionData(descriptor, sessionId);
    const { busyId, actionError, run } = useRunAction(state);
    const items = parseListItems(state.data);
    const actions = validActions(descriptor);
    const itemActions = actions.filter((a) => a.scope === "item");
    const panelActions = actions.filter((a) => a.scope !== "item");
    return (
        <PanelShell descriptor={descriptor}>
            <DataStateView state={state} actionError={actionError}>
                {items.length === 0 ? (
                    <p className="text-sm text-muted-foreground">
                        {t("plugins.noItems")}
                    </p>
                ) : (
                    <ul className="space-y-2">
                        {items.map((item, index) => {
                            const rowId =
                                typeof item.id === "string" ||
                                typeof item.id === "number"
                                    ? String(item.id)
                                    : String(index);
                            const heading =
                                textValue(item, "title", "label", "name", "id") ||
                                "Untitled";
                            const subtitle = textValue(
                                item,
                                "subtitle",
                                "description",
                            );
                            const status = textValue(item, "status", "state");
                            return (
                                <li
                                    key={rowId}
                                    data-item-id={item.id !== undefined ? String(item.id) : undefined}
                                    className="text-sm"
                                >
                                    <span className="flex items-start gap-2">
                                        <span className="min-w-0 flex-1">
                                            <span className="block break-words">
                                                {heading}
                                            </span>
                                            {subtitle ? (
                                                <span className="block truncate text-xs text-muted-foreground">
                                                    {subtitle}
                                                </span>
                                            ) : null}
                                        </span>
                                        {status ? (
                                            <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                                                {status}
                                            </span>
                                        ) : null}
                                    </span>
                                    {itemActions.length > 0 ? (
                                        <span className="mt-1 flex flex-wrap gap-2">
                                            {itemActions.map((action) => (
                                                <button
                                                    key={action.id}
                                                    type="button"
                                                    disabled={busyId !== null}
                                                    onClick={() =>
                                                        run(action, item)
                                                    }
                                                    className="rounded-md border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                                                >
                                                    {action.label}
                                                </button>
                                            ))}
                                        </span>
                                    ) : null}
                                </li>
                            );
                        })}
                    </ul>
                )}
                <PanelActions
                    actions={panelActions}
                    busyId={busyId}
                    onRun={(action) => run(action)}
                />
            </DataStateView>
        </PanelShell>
    );
}

function KeyValuePanel({
    descriptor,
    sessionId,
}: {
    descriptor: NovaPluginContribution;
    sessionId: string | null;
}) {
    const { t } = useTranslation();
    const state = usePluginContributionData(descriptor, sessionId);
    const { busyId, actionError, run } = useRunAction(state);
    const entries = parseKeyValueEntries(state.data);
    const panelActions = validActions(descriptor).filter(
        (a) => a.scope !== "item",
    );
    return (
        <PanelShell descriptor={descriptor}>
            <DataStateView state={state} actionError={actionError}>
                {entries.length === 0 ? (
                    <p className="text-sm text-muted-foreground">
                        {t("plugins.noEntries")}
                    </p>
                ) : (
                    <dl className="space-y-1 text-sm">
                        {entries.map((entry) => (
                            <div
                                key={entry.key}
                                className="flex items-baseline gap-2"
                            >
                                <dt className="shrink-0 text-muted-foreground">
                                    {entry.key}
                                </dt>
                                <dd className="min-w-0 flex-1 break-words">
                                    {entry.value}
                                </dd>
                            </div>
                        ))}
                    </dl>
                )}
                <PanelActions
                    actions={panelActions}
                    busyId={busyId}
                    onRun={(action) => run(action)}
                />
            </DataStateView>
        </PanelShell>
    );
}

function MarkdownPanel({
    descriptor,
    sessionId,
}: {
    descriptor: NovaPluginContribution;
    sessionId: string | null;
}) {
    const { t } = useTranslation();
    const state = usePluginContributionData(descriptor, sessionId);
    const { busyId, actionError, run } = useRunAction(state);
    const text =
        parseMarkdownText(state.data) ||
        stringField(descriptor.props, "text") ||
        "";
    const panelActions = validActions(descriptor).filter(
        (a) => a.scope !== "item",
    );
    return (
        <PanelShell descriptor={descriptor}>
            <DataStateView state={state} actionError={actionError}>
                {text ? (
                    <MarkdownBody text={escapeHtmlAngles(text)} />
                ) : (
                    <p className="text-sm text-muted-foreground">
                        {t("plugins.noContent")}
                    </p>
                )}
                <PanelActions
                    actions={panelActions}
                    busyId={busyId}
                    onRun={(action) => run(action)}
                />
            </DataStateView>
        </PanelShell>
    );
}

/** A descriptor or code-registered panel (which carries a render factory). */
type PanelItem = NovaPluginContribution & {
    render?: (ctx: { sessionId: string | null }) => ReactNode;
    code?: (ctx: { sessionId: string | null }) => ReactNode;
};

function isCodeEligible(item: PanelItem): boolean {
    if (!isRecord(item)) return false;
    if (typeof item.plugin !== "string" || item.plugin === "") return false;
    if (typeof item.id !== "string" || item.id === "") return false;
    if (item.client !== "both" && item.client !== "gui") return false;
    if (!SIDE_PANEL_SLOTS.has(item.slot)) return false;
    if (typeof item.render === "function" || typeof item.code === "function") {
        return true;
    }
    return isEligible(item);
}

function isEligible(descriptor: NovaPluginContribution): boolean {
    if (!isRecord(descriptor)) return false;
    if (typeof descriptor.plugin !== "string" || descriptor.plugin === "") {
        return false;
    }
    if (typeof descriptor.id !== "string" || descriptor.id === "") {
        return false;
    }
    if (descriptor.client !== "both" && descriptor.client !== "gui") {
        return false;
    }
    if (!SIDE_PANEL_SLOTS.has(descriptor.slot)) return false;
    if (!KNOWN_KINDS.has(descriptor.kind)) return false;
    if (descriptor.kind === "task-board") return true;
    const route = descriptor.data?.route;
    if (typeof route === "string" && route !== "") return true;
    return (
        descriptor.kind === "markdown" &&
        stringField(descriptor.props, "text") !== ""
    );
}

/**
 * Host-rendered plugin contributions for the right-hand slot.
 *
 * Closed catalog: `task-board` renders from the host task store; `list`,
 * `key-value`, and `markdown` fetch through the plugin proxy (see
 * lib/plugin-data). GUI code entrypoints (lib/plugin-code-loader) register
 * additional panels through the same pipeline; a descriptor with the same
 * (plugin, id) as a code panel wins, mirroring the server manifest. Both
 * "side-panel" and the legacy "gui-right-panel" slots render here, for
 * `both`/`gui` clients only.
 */
export function PluginContributionsPanel() {
    const [descriptors, setDescriptors] = useState<NovaPluginContribution[]>(
        [],
    );
    const [codePanels, setCodePanels] = useState<RegisteredCodePanel[]>(() =>
        getCodePanels(),
    );
    const currentThreadId = useConversationStore((s) => s.currentThreadId);
    const tasksById = useBackgroundTaskStore((s) => s.tasksById);
    const tasksBySession = useBackgroundTaskStore((s) => s.tasksBySession);

    useEffect(() => {
        let cancelled = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const refetch = () => {
            void fetchPluginContributions().then((items) => {
                // null = fetch failed; keep the last good descriptor set
                // rather than hiding every panel on a transient error.
                if (!cancelled && items !== null) {
                    setDescriptors(items);
                }
            });
        };
        refetch();
        // Any session's contributions-changed frame refreshes the descriptor
        // set; debounced because a snapshot reseed can arrive in a burst.
        const prefix = "nova::contributions-changed::";
        const unsubscribe = usePluginFrameStore.subscribe((state, prev) => {
            const changed = Object.keys(state.seqByKey).some(
                (key) =>
                    key.startsWith(prefix) &&
                    state.seqByKey[key] !== prev.seqByKey[key],
            );
            if (!changed) return;
            if (timer !== undefined) clearTimeout(timer);
            timer = setTimeout(refetch, 250);
        });
        return () => {
            cancelled = true;
            unsubscribe();
            if (timer !== undefined) clearTimeout(timer);
        };
    }, []);

    useEffect(() => {
        const unsubscribe = subscribeCodePanels(() =>
            setCodePanels(getCodePanels()),
        );
        return () => {
            unsubscribe();
            disposeAllGuiCodeEntrypoints();
        };
    }, []);

    useEffect(() => {
        void loadGuiCodeEntrypoints(descriptors);
    }, [descriptors]);

    const eligible = useMemo(
        () =>
            descriptors
                .filter(isEligible)
                .sort((a, b) => (a.order ?? 0) - (b.order ?? 0)),
        [descriptors],
    );

    // Descriptor wins over a code panel with the same (plugin, id); dispose
    // the shadowed registration so it does not linger in the loader.
    useEffect(() => {
        const descriptorKeys = new Set(
            eligible.map((item) => `${item.plugin}/${item.id}`),
        );
        for (const panel of codePanels) {
            if (!descriptorKeys.has(`${panel.plugin}/${panel.id}`)) continue;
            if (disposeCodePanel(panel.plugin, panel.id)) {
                console.warn(
                    `plugin ${panel.plugin} code panel ${panel.id} ignored: descriptor with same id wins`,
                );
            }
        }
    }, [codePanels, eligible]);

    const merged = useMemo<PanelItem[]>(() => {
        const descriptorKeys = new Set(
            eligible.map((item) => `${item.plugin}/${item.id}`),
        );
        const codeItems = codePanels.filter(
            (panel) =>
                !descriptorKeys.has(`${panel.plugin}/${panel.id}`) &&
                isCodeEligible(panel),
        );
        return [...eligible, ...codeItems].sort(
            (a, b) => (a.order ?? 0) - (b.order ?? 0),
        );
    }, [codePanels, eligible]);

    const tasks = useMemo(() => {
        const byId = new Map<string, NovaBackgroundTask>();
        for (const task of tasksBySession[currentThreadId] ?? []) {
            byId.set(task.task_id, task);
        }
        for (const task of Object.values(tasksById)) {
            byId.set(task.task_id, task);
        }
        return [...byId.values()]
            .filter(
                (task) =>
                    task.kind === "subagent" &&
                    task.session_id === currentThreadId,
            )
            .sort((a, b) => b.created_at_ms - a.created_at_ms);
    }, [currentThreadId, tasksById, tasksBySession]);

    const visible = merged.filter(
        (item) => item.kind !== "task-board" || tasks.length > 0,
    );
    if (visible.length === 0) {
        return null;
    }

    return (
        <aside
            data-slot="plugin-contributions"
            className="hidden w-72 shrink-0 flex-col gap-3 overflow-y-auto border-l border-border bg-background p-3 lg:flex"
        >
            {visible.map((item) => {
                const codeRender = item.render ?? item.code;
                return (
                    <PluginPanelErrorBoundary
                        key={`${item.plugin}/${item.id}`}
                        fallbackLabel={item.id}
                    >
                        {codeRender ? (
                            <PanelShell descriptor={item}>
                                {codeRender({ sessionId: currentThreadId })}
                            </PanelShell>
                        ) : item.kind === "task-board" ? (
                            <TaskBoard tasks={tasks} />
                        ) : item.kind === "list" ? (
                            <ListPanel
                                descriptor={item}
                                sessionId={currentThreadId}
                            />
                        ) : item.kind === "key-value" ? (
                            <KeyValuePanel
                                descriptor={item}
                                sessionId={currentThreadId}
                            />
                        ) : (
                            <MarkdownPanel
                                descriptor={item}
                                sessionId={currentThreadId}
                            />
                        )}
                    </PluginPanelErrorBoundary>
                );
            })}
        </aside>
    );
}
