import { PencilIcon, PlusIcon, Trash2Icon, UploadIcon } from "lucide-react";
import { useMemo, useRef, useState, type ChangeEvent } from "react";
import { useTranslation } from "react-i18next";

import { deleteAgent, importAgent, listAgents } from "../../../lib/nova-api";
import type {
    NovaAgent,
    NovaAgentMode,
    NovaModelRecord,
} from "../../../types/nova";
import { Button } from "../../ui/button";
import {
    Dialog,
    DialogClose,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "../../ui/dialog";
import { AgentDialog } from "./agent-dialog";

export interface AgentsManagerContentProps {
    agents: NovaAgent[];
    models: NovaModelRecord[];
    workspaceDir?: string | null;
    onAgentsChanged: (agents: NovaAgent[]) => void;
}

const MODE_ORDER: NovaAgentMode[] = ["primary", "subagent"];

const MODE_LABEL_KEY: Record<NovaAgentMode, string> = {
    primary: "agentManager.primaryAgents",
    subagent: "agentManager.subagentAgents",
};

function agentModeOf(agent: NovaAgent): NovaAgentMode {
    if (agent.mode === "primary" || agent.mode === "subagent") {
        return agent.mode;
    }
    return agent.kind === "sub" ? "subagent" : "primary";
}

function agentSource(agent: NovaAgent): "builtin" | "user" | "project" {
    return agent.source ?? "user";
}

function isEditable(agent: NovaAgent): boolean {
    if (agentSource(agent) !== "user") {
        return false;
    }
    return agent.editable_fields?.length !== 0;
}

function canDelete(agent: NovaAgent): boolean {
    return isEditable(agent) && agent.kind !== "main";
}

const SOURCE_LABEL_KEY: Record<
    "builtin" | "user" | "project",
    string
> = {
    builtin: "agentManager.sourceBuiltin",
    user: "agentManager.sourceUser",
    project: "agentManager.sourceProject",
};

function AgentRow({
    agent,
    models,
    onEdit,
    onDelete,
}: {
    agent: NovaAgent;
    models: NovaModelRecord[];
    onEdit: () => void;
    onDelete: () => void;
}) {
    const { t } = useTranslation();
    const modelLabel = useMemo(() => {
        if (!agent.provider || !agent.model) {
            return t("agentManager.noModel");
        }
        const match = models.find(
            (model) =>
                model.provider === agent.provider &&
                model.model === agent.model,
        );
        return match?.label ?? `${agent.provider}:${agent.model}`;
    }, [agent, models, t]);
    const editable = isEditable(agent);
    const deletable = canDelete(agent);
    const isSubagent = agentModeOf(agent) === "subagent";
    const source = agentSource(agent);

    return (
        <div className="rounded-lg border bg-card p-3">
            <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-medium">
                            {agent.name || agent.key}
                        </span>
                        <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                            {agent.key}
                        </span>
                        <span className="rounded bg-muted/60 px-1.5 py-0.5 text-[11px] text-muted-foreground">
                            {t(SOURCE_LABEL_KEY[source])}
                        </span>
                        {!editable ? (
                            <span className="rounded bg-muted/60 px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                {t("agentManager.readOnly")}
                            </span>
                        ) : null}
                        {isSubagent && agent.posture ? (
                            <span className="rounded bg-muted/60 px-1.5 py-0.5 text-[11px] text-muted-foreground">
                                {agent.posture === "read_only"
                                    ? t("agentManager.postureReadOnly")
                                    : t("agentManager.postureFull")}
                            </span>
                        ) : null}
                    </div>
                    {agent.description ? (
                        <p className="mt-1 break-words text-sm text-muted-foreground">
                            {agent.description}
                        </p>
                    ) : null}
                    <p className="mt-0.5 truncate text-xs text-muted-foreground/70">
                        {modelLabel}
                    </p>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        className="relative after:absolute after:-inset-2 after:content-['']"
                        aria-label={t("modelSelector.edit")}
                        title={
                            editable
                                ? t("modelSelector.edit")
                                : t("agentManager.cannotEdit")
                        }
                        disabled={!editable}
                        onClick={onEdit}
                    >
                        <PencilIcon className="size-4" />
                    </Button>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        className="relative after:absolute after:-inset-2 after:content-['']"
                        aria-label={t("modelSelector.delete")}
                        title={
                            deletable
                                ? t("modelSelector.delete")
                                : t("agentManager.cannotDelete")
                        }
                        disabled={!deletable}
                        onClick={onDelete}
                    >
                        <Trash2Icon className="size-4" />
                    </Button>
                </div>
            </div>
        </div>
    );
}

export function AgentsManagerContent({
    agents,
    models,
    workspaceDir = null,
    onAgentsChanged,
}: AgentsManagerContentProps) {
    const { t } = useTranslation();
    const [dialogMode, setDialogMode] = useState<
        { type: "create" } | { type: "edit"; agent: NovaAgent } | null
    >(null);
    const [agentToDelete, setAgentToDelete] = useState<NovaAgent | null>(null);
    const [deleting, setDeleting] = useState(false);
    const [deleteError, setDeleteError] = useState<string | null>(null);
    const [actionError, setActionError] = useState<string | null>(null);
    const [importing, setImporting] = useState(false);
    const [importNotice, setImportNotice] = useState<string | null>(null);
    const [importScope, setImportScope] = useState<"user" | "project">("user");
    const fileInputRef = useRef<HTMLInputElement>(null);
    const effectiveImportScope = workspaceDir ? importScope : "user";

    async function handleImportFile(event: ChangeEvent<HTMLInputElement>) {
        const file = event.target.files?.[0];
        event.target.value = "";
        if (!file) {
            return;
        }
        setImporting(true);
        setActionError(null);
        setImportNotice(null);
        try {
            const baseName = file.name.replace(/\.(md|markdown)$/i, "");
            const { warnings } = await importAgent(await file.text(), {
                key: baseName || undefined,
                scope: effectiveImportScope,
                workspaceDir,
            });
            onAgentsChanged(await listAgents(workspaceDir));
            setImportNotice(
                warnings.length > 0
                    ? t("agentManager.importedWithWarnings", {
                          warnings: warnings.join(" "),
                      })
                    : t("agentManager.imported"),
            );
        } catch (error) {
            setActionError(
                error instanceof Error ? error.message : String(error),
            );
        } finally {
            setImporting(false);
        }
    }

    async function handleConfirmDelete() {
        if (!agentToDelete) {
            return;
        }
        setDeleting(true);
        setDeleteError(null);
        try {
            await deleteAgent(agentToDelete.key, workspaceDir);
            onAgentsChanged(await listAgents(workspaceDir));
            setAgentToDelete(null);
        } catch (error) {
            setDeleteError(
                error instanceof Error ? error.message : String(error),
            );
        } finally {
            setDeleting(false);
        }
    }

    return (
        <>
            <div className="pr-1">
                <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
                    <input
                        ref={fileInputRef}
                        type="file"
                        accept=".md,.markdown,text/markdown"
                        className="hidden"
                        onChange={handleImportFile}
                    />
                    {workspaceDir ? (
                        <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                            {t("agentManager.scope")}
                            <select
                                value={effectiveImportScope}
                                onChange={(event) =>
                                    setImportScope(
                                        event.target.value as
                                            | "user"
                                            | "project",
                                    )
                                }
                                aria-label={t("agentManager.scope")}
                                className="h-7 rounded-md border border-border bg-background px-1.5 text-xs text-foreground"
                            >
                                <option value="user">
                                    {t("agentManager.sourceUser")}
                                </option>
                                <option value="project">
                                    {t("agentManager.sourceProject")}
                                </option>
                            </select>
                        </label>
                    ) : null}
                    <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={importing}
                        onClick={() => {
                            setActionError(null);
                            setImportNotice(null);
                            fileInputRef.current?.click();
                        }}
                    >
                        <UploadIcon className="size-4" />
                        {importing
                            ? t("agentManager.importing")
                            : t("agentManager.importAgent")}
                    </Button>
                    <Button
                        type="button"
                        size="sm"
                        onClick={() => {
                            setActionError(null);
                            setDialogMode({ type: "create" });
                        }}
                    >
                        <PlusIcon className="size-4" />
                        {t("agentManager.createAgent")}
                    </Button>
                </div>
                        {agents.length === 0 ? (
                            <p className="py-6 text-center text-sm text-muted-foreground">
                                {t("agentManager.empty")}
                            </p>
                        ) : null}
                        {MODE_ORDER.map((agentMode) => {
                            const group = agents.filter(
                                (agent) => agentModeOf(agent) === agentMode,
                            );
                            if (group.length === 0) {
                                return null;
                            }
                            return (
                                <div key={agentMode} className="mb-4 last:mb-0">
                                    <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                        {t(MODE_LABEL_KEY[agentMode])} (
                                        {group.length})
                                    </h3>
                                    <div className="flex flex-col gap-2">
                                        {group.map((agent) => (
                                            <AgentRow
                                                key={agent.key}
                                                agent={agent}
                                                models={models}
                                                onEdit={() => {
                                                    setActionError(null);
                                                    setDialogMode({
                                                        type: "edit",
                                                        agent,
                                                    });
                                                }}
                                                onDelete={() => {
                                                    setDeleteError(null);
                                                    setAgentToDelete(agent);
                                                }}
                                            />
                                        ))}
                                    </div>
                                </div>
                            );
                        })}
                        {actionError ? (
                            <p className="mt-2 text-xs text-destructive">
                                {actionError}
                            </p>
                        ) : null}
                        {importNotice ? (
                            <p className="mt-2 text-xs text-muted-foreground">
                                {importNotice}
                            </p>
                        ) : null}
                    </div>

            {dialogMode ? (
                <AgentDialog
                    key={
                        dialogMode.type === "edit"
                            ? dialogMode.agent.key
                            : "create"
                    }
                    open={dialogMode !== null}
                    onOpenChange={(next) => {
                        if (!next) {
                            setDialogMode(null);
                        }
                    }}
                    mode={dialogMode}
                    models={models}
                    workspaceDir={workspaceDir}
                    onMutated={(nextAgents) => {
                        onAgentsChanged(nextAgents);
                        setActionError(null);
                    }}
                />
            ) : null}

            <Dialog
                open={agentToDelete !== null}
                onOpenChange={(next) => {
                    if (!next) {
                        setAgentToDelete(null);
                        setDeleteError(null);
                    }
                }}
            >
                <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-sm">
                    <DialogHeader>
                        <DialogTitle>
                            {t("agentManager.deleteConfirmTitle")}
                        </DialogTitle>
                        <DialogDescription>
                            {t("agentManager.deleteConfirmDescription", {
                                key: agentToDelete?.key ?? "",
                            })}
                        </DialogDescription>
                    </DialogHeader>
                    {deleteError ? (
                        <p className="text-sm text-destructive">
                            {deleteError}
                        </p>
                    ) : null}
                    <DialogFooter>
                        <DialogClose asChild>
                            <Button type="button" variant="outline">
                                {t("common.cancel")}
                            </Button>
                        </DialogClose>
                        <Button
                            type="button"
                            variant="destructive"
                            disabled={deleting}
                            onClick={() => void handleConfirmDelete()}
                        >
                            {deleting
                                ? t("agentManager.deleting")
                                : t("modelSelector.delete")}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </>
    );
}
