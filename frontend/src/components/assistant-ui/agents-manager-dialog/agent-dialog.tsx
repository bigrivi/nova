import { useState } from "react";
import { useTranslation } from "react-i18next";

import { createAgent, listAgents, updateAgent } from "../../../lib/nova-api";
import type {
    NovaAgent,
    NovaAgentMode,
    NovaAgentPosture,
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
import { inputClassName } from "../models-manager-dialog/types";

export const AGENT_KEY_PATTERN = /^[a-z0-9-]{3,32}$/;

type AgentDialogProps = {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    mode: { type: "create" } | { type: "edit"; agent: NovaAgent };
    models: NovaModelRecord[];
    workspaceDir?: string | null;
    onMutated: (nextAgents: NovaAgent[]) => void;
};

function modelIdFor(model: NovaModelRecord): string {
    return `${model.provider}:${model.model}`;
}

function splitModelId(modelId: string): {
    provider: string;
    model: string;
} | null {
    const separator = modelId.indexOf(":");
    if (separator <= 0) {
        return null;
    }
    const provider = modelId.slice(0, separator);
    const model = modelId.slice(separator + 1);
    if (!provider || !model) {
        return null;
    }
    return { provider, model };
}

function agentModeOf(agent: NovaAgent): NovaAgentMode {
    if (agent.mode === "primary" || agent.mode === "subagent") {
        return agent.mode;
    }
    return agent.kind === "sub" ? "subagent" : "primary";
}

export function AgentDialog({
    open,
    onOpenChange,
    mode,
    models,
    workspaceDir = null,
    onMutated,
}: AgentDialogProps) {
    const { t } = useTranslation();
    const editing = mode.type === "edit" ? mode.agent : null;
    const editingMode = editing ? agentModeOf(editing) : null;

    const [key, setKey] = useState("");
    const [name, setName] = useState(editing?.name ?? "");
    const [description, setDescription] = useState(
        editing?.description ?? "",
    );
    const [modelId, setModelId] = useState(() => {
        if (editing?.provider && editing?.model) {
            const currentId = `${editing.provider}:${editing.model}`;
            if (models.some((model) => modelIdFor(model) === currentId)) {
                return currentId;
            }
        }
        return models[0] ? modelIdFor(models[0]) : "";
    });
    const [agentMode, setAgentMode] = useState<NovaAgentMode>(
        editing ? agentModeOf(editing) : "primary",
    );
    const [posture, setPosture] = useState<NovaAgentPosture>(
        editing?.posture ?? "full",
    );
    const [scope, setScope] = useState<"user" | "project">("user");
    const effectiveScope = workspaceDir ? scope : "user";
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    const isSubagent = editing ? editingMode === "subagent" : agentMode === "subagent";

    async function handleSave() {
        setError(null);
        const split = splitModelId(modelId);
        if (!split) {
            setError(t("agentManager.modelRequired"));
            return;
        }
        if (!editing && !AGENT_KEY_PATTERN.test(key)) {
            setError(t("agentManager.keyHint"));
            return;
        }
        if (!editing && !name.trim()) {
            setError(t("agentManager.nameRequired"));
            return;
        }
        setSaving(true);
        try {
            if (editing) {
                await updateAgent(
                    editing.key,
                    {
                        provider: split.provider,
                        model: split.model,
                    },
                    workspaceDir,
                );
            } else {
                const subagent = agentMode === "subagent";
                await createAgent(
                    {
                        key,
                        name: name.trim(),
                        description: description.trim(),
                        provider: split.provider,
                        model: split.model,
                        mode: agentMode,
                        posture: subagent ? posture : undefined,
                    },
                    { scope: effectiveScope, workspaceDir },
                );
            }
            onMutated(await listAgents(workspaceDir));
            onOpenChange(false);
        } catch (saveError) {
            setError(
                saveError instanceof Error
                    ? saveError.message
                    : String(saveError),
            );
        } finally {
            setSaving(false);
        }
    }

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="max-h-[85dvh] overflow-y-auto">
                <DialogHeader>
                    <DialogTitle>
                        {editing
                            ? t("agentManager.editAgent")
                            : t("agentManager.createAgent")}
                    </DialogTitle>
                    <DialogDescription>
                        {editing
                            ? t("agentManager.editAgentDescription")
                            : t("agentManager.createAgentDescription")}
                    </DialogDescription>
                </DialogHeader>

                <div className="space-y-3">
                    {!editing ? (
                        <label className="block space-y-1">
                            <span className="text-xs font-medium text-foreground">
                                {t("agentManager.key")}
                            </span>
                            <input
                                value={key}
                                onChange={(event) =>
                                    setKey(event.target.value)
                                }
                                className={inputClassName}
                                placeholder={t(
                                    "agentManager.keyPlaceholder",
                                )}
                            />
                            <span className="block text-[11px] text-muted-foreground">
                                {t("agentManager.keyHint")}
                            </span>
                        </label>
                    ) : null}
                    <label className="block space-y-1">
                        <span className="text-xs font-medium text-foreground">
                            {t("agentManager.name")}
                        </span>
                        <input
                            value={name}
                            onChange={(event) =>
                                setName(event.target.value)
                            }
                            className={inputClassName}
                            placeholder={t("agentManager.namePlaceholder")}
                        />
                    </label>
                    {!editing ? (
                        <label className="block space-y-1">
                            <span className="text-xs font-medium text-foreground">
                                {t("agentManager.description")}
                            </span>
                            <input
                                value={description}
                                onChange={(event) =>
                                    setDescription(event.target.value)
                                }
                                className={inputClassName}
                                placeholder={t(
                                    "agentManager.descriptionPlaceholder",
                                )}
                            />
                        </label>
                    ) : null}
                    <label className="block space-y-1">
                        <span className="text-xs font-medium text-foreground">
                            {t("agentManager.model")}
                        </span>
                        <select
                            value={modelId}
                            onChange={(event) =>
                                setModelId(event.target.value)
                            }
                            className={inputClassName}
                        >
                            {models.length === 0 ? (
                                <option value="">
                                    {t("agentManager.noModelsAvailable")}
                                </option>
                            ) : null}
                            {models.map((model) => (
                                <option
                                    key={model.id}
                                    value={modelIdFor(model)}
                                >
                                    {model.provider_name
                                        ? `${model.provider_name} / ${model.label}`
                                        : model.label}
                                </option>
                            ))}
                        </select>
                    </label>
                    {!editing && workspaceDir ? (
                        <label className="block space-y-1">
                            <span className="text-xs font-medium text-foreground">
                                {t("agentManager.scope")}
                            </span>
                            <select
                                value={effectiveScope}
                                onChange={(event) =>
                                    setScope(
                                        event.target.value as
                                            | "user"
                                            | "project",
                                    )
                                }
                                className={inputClassName}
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
                    <label className="block space-y-1">
                        <span className="text-xs font-medium text-foreground">
                            {t("agentManager.mode")}
                        </span>
                        <select
                            value={editing ? editingMode ?? "primary" : agentMode}
                            disabled={Boolean(editing)}
                            onChange={(event) =>
                                setAgentMode(
                                    event.target.value as NovaAgentMode,
                                )
                            }
                            className={inputClassName}
                        >
                            <option value="primary">
                                {t("agentManager.modePrimary")}
                            </option>
                            <option value="subagent">
                                {t("agentManager.modeSubagent")}
                            </option>
                        </select>
                        {!editing ? (
                            <span className="block text-[11px] text-muted-foreground">
                                {t("agentManager.modeHint")}
                            </span>
                        ) : null}
                    </label>
                    {isSubagent && !editing ? (
                        <label className="block space-y-1">
                            <span className="text-xs font-medium text-foreground">
                                {t("agentManager.posture")}
                            </span>
                            <select
                                value={posture}
                                onChange={(event) =>
                                    setPosture(
                                        event.target.value as NovaAgentPosture,
                                    )
                                }
                                className={inputClassName}
                            >
                                <option value="full">
                                    {t("agentManager.postureFull")}
                                </option>
                                <option value="read_only">
                                    {t("agentManager.postureReadOnly")}
                                </option>
                            </select>
                            <span className="block text-[11px] text-muted-foreground">
                                {t("agentManager.postureHint")}
                            </span>
                        </label>
                    ) : null}
                    {editing && editingMode === "subagent" ? (
                        <div className="block space-y-1">
                            <span className="text-xs font-medium text-foreground">
                                {t("agentManager.posture")}
                            </span>
                            <select
                                value={posture}
                                disabled
                                className={inputClassName}
                            >
                                <option value="full">
                                    {t("agentManager.postureFull")}
                                </option>
                                <option value="read_only">
                                    {t("agentManager.postureReadOnly")}
                                </option>
                            </select>
                            <span className="block text-[11px] text-muted-foreground">
                                {t("agentManager.postureReadonlyNote")}
                            </span>
                        </div>
                    ) : null}
                    {error ? (
                        <p className="text-xs text-destructive">{error}</p>
                    ) : null}
                </div>

                <DialogFooter>
                    <DialogClose asChild>
                        <Button type="button" size="sm" variant="outline">
                            {t("common.cancel")}
                        </Button>
                    </DialogClose>
                    <Button
                        type="button"
                        size="sm"
                        disabled={saving}
                        onClick={() => void handleSave()}
                    >
                        {editing
                            ? t("modelSelector.saveChanges")
                            : t("agentManager.create")}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
