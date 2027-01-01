import { Folder, X } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { listProjects } from "../../lib/nova-api";
import { useConversationStore } from "../../stores/conversation-store";
import type { NovaAgent, NovaProject } from "../../types/nova";
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from "../ui/dropdown-menu";
import { AgentAvatar } from "./agent-avatar";
import {
    ModelSelectorContent,
    ModelSelectorEmpty,
    ModelSelectorItem,
    ModelSelectorList,
    ModelSelectorRoot,
    ModelSelectorSearch,
    ModelSelectorTrigger,
    type ModelOption,
} from "./elements/model-selector";

function chattable(agents: NovaAgent[]): NovaAgent[] {
    return agents.filter((agent) =>
        agent.mode != null ? agent.mode === "primary" : agent.kind === "main",
    );
}

function ComposerAgentSelect({
    agents,
    selectedAgentKey,
    onSelect,
}: {
    agents: NovaAgent[];
    selectedAgentKey: string | null;
    onSelect: (agentKey: string) => void;
}) {
    const { t } = useTranslation();
    const list = useMemo(() => chattable(agents), [agents]);
    const selected =
        list.find((agent) => agent.key === selectedAgentKey) ?? null;
    const options = useMemo<ModelOption[]>(
        () =>
            list.map((agent) => ({
                id: agent.key,
                name: agent.name || agent.key,
                description: agent.description || undefined,
                icon: (
                    <AgentAvatar
                        agentKey={agent.key}
                        name={agent.name || agent.key}
                        size="md"
                    />
                ),
                keywords: [
                    agent.name,
                    agent.key,
                    agent.description ?? "",
                ],
            })),
        [list],
    );

    return (
        <ModelSelectorRoot
            models={options}
            value={selectedAgentKey ?? undefined}
            onValueChange={onSelect}
        >
            <ModelSelectorTrigger
                aria-label={t("agentSelector.activeAgent")}
                title={selected?.name ?? t("agentSelector.noAgentsAvailable")}
                size="sm"
                className="h-auto max-w-full min-w-0 gap-1.5 rounded-md border-0 bg-transparent px-[7px] py-[2px] text-[12.5px] font-medium text-weak-strong shadow-none hover:bg-muted/60 hover:text-primary focus:bg-accent/60 focus:text-primary [&_svg]:size-3 [&>svg]:text-weak-strong [&>svg]:opacity-100"
            >
                {selected ? (
                    <span className="flex min-w-0 items-center gap-1.5">
                        <AgentAvatar
                            agentKey={selected.key}
                            name={selected.name || selected.key}
                        />
                        <span className="min-w-0 truncate">
                            @{selected.name || selected.key}
                        </span>
                    </span>
                ) : (
                    <span className="text-weak-strong">
                        {t("agentSelector.noAgentsAvailable")}
                    </span>
                )}
            </ModelSelectorTrigger>
            <ModelSelectorContent align="start" searchable>
                <ModelSelectorSearch
                    placeholder={t("agentSelector.searchAgents")}
                />
                <ModelSelectorList>
                    <ModelSelectorEmpty>
                        {t("agentSelector.noMatchingAgents")}
                    </ModelSelectorEmpty>
                    {options.map((option) => (
                        <ModelSelectorItem key={option.id} model={option} />
                    ))}
                </ModelSelectorList>
            </ModelSelectorContent>
        </ModelSelectorRoot>
    );
}

export type ComposerContextBarProps = {
    isNewChat: boolean;
    agents: NovaAgent[];
    selectedAgentKey: string | null;
    onSelectAgent: (agentKey: string) => void;
    sessionAgentKey: string | null;
    draftProjectName: string | null;
    sessionProjectName: string | null;
    onRemoveProject: () => void;
    /** Defaults to the conversation store's draft-project setter. */
    onSelectProject?: (projectId: string) => void;
};

function DraftProjectSelect({
    onSelectProject,
}: {
    onSelectProject?: (projectId: string) => void;
}) {
    const { t } = useTranslation();
    const [projects, setProjects] = useState<NovaProject[] | null>(null);

    const handleOpenChange = (open: boolean) => {
        if (!open) {
            return;
        }
        void listProjects()
            .then(setProjects)
            .catch((error) => {
                console.error("Failed to list projects:", error);
                setProjects([]);
            });
    };

    const handleSelect = (projectId: string) => {
        if (onSelectProject) {
            onSelectProject(projectId);
        } else {
            useConversationStore.getState().setDraftProjectId(projectId);
        }
    };

    return (
        <DropdownMenu onOpenChange={handleOpenChange}>
            <DropdownMenuTrigger asChild>
                <button
                    type="button"
                    className="flex min-w-0 items-center gap-[5px] rounded-md px-[7px] py-[2px] text-[12.5px] text-weak-strong transition-colors hover:bg-muted/60 hover:text-foreground focus:bg-accent/60 focus:text-primary focus-visible:outline-none"
                >
                    <Folder
                        aria-hidden
                        className="block size-3 shrink-0 opacity-60"
                    />
                    <span className="min-w-0 truncate">
                        {t("composer.selectProject")}
                    </span>
                </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
                align="start"
                side="bottom"
                className="max-h-[min(50vh,var(--radix-dropdown-menu-content-available-height))] w-56 overflow-y-auto"
            >
                {projects?.length ? (
                    projects.map((project) => (
                        <DropdownMenuItem
                            key={project.id}
                            onSelect={() => handleSelect(project.id)}
                        >
                            <Folder
                                aria-hidden
                                className="mt-[3px] size-4 shrink-0 text-muted-foreground"
                            />
                            <span className="truncate">{project.name}</span>
                        </DropdownMenuItem>
                    ))
                ) : (
                    <DropdownMenuItem disabled>
                        {t("sidebar.noMatchingProjects")}
                    </DropdownMenuItem>
                )}
            </DropdownMenuContent>
        </DropdownMenu>
    );
}

export function ComposerContextBar({
    isNewChat,
    agents,
    selectedAgentKey,
    onSelectAgent,
    sessionAgentKey,
    draftProjectName,
    sessionProjectName,
    onRemoveProject,
    onSelectProject,
}: ComposerContextBarProps) {
    const { t } = useTranslation();

    if (isNewChat) {
        if (!draftProjectName) {
            return (
                <div className="flex min-w-0 items-center">
                    <ComposerAgentSelect
                        agents={agents}
                        selectedAgentKey={selectedAgentKey}
                        onSelect={onSelectAgent}
                    />
                    <span
                        aria-hidden
                        className="mx-[7px] ml-[5px] h-3.5 w-px shrink-0 bg-border"
                    />
                    <DraftProjectSelect onSelectProject={onSelectProject} />
                </div>
            );
        }
        return (
            <div className="flex min-w-0 items-center">
                <ComposerAgentSelect
                    agents={agents}
                    selectedAgentKey={selectedAgentKey}
                    onSelect={onSelectAgent}
                />
                <span
                    aria-hidden
                    className="mx-[7px] ml-[5px] h-3.5 w-px shrink-0 bg-border"
                />
                <span className="flex min-w-0 items-center gap-[5px] rounded-md py-[2px] pl-[7px] pr-[3px] text-[12.5px] text-weak-strong transition-colors hover:bg-muted/60 hover:text-foreground">
                    <Folder
                        aria-hidden
                        className="block size-3 shrink-0 opacity-60"
                    />
                    <span
                        className="max-w-40 truncate"
                        title={draftProjectName}
                    >
                        {draftProjectName}
                    </span>
                    <button
                        type="button"
                        onClick={onRemoveProject}
                        title={t("composer.removeProject")}
                        aria-label={t("composer.removeProject")}
                        className="inline-flex size-[18px] shrink-0 items-center justify-center rounded-full text-muted-foreground/70 transition-colors hover:bg-primary/10 hover:text-primary"
                    >
                        <X className="size-2.5" />
                    </button>
                </span>
            </div>
        );
    }

    const sessionAgent =
        agents.find((agent) => agent.key === sessionAgentKey) ?? null;
    const agentLabel = sessionAgent
        ? (sessionAgent.name || sessionAgent.key)
        : (sessionAgentKey ?? selectedAgentKey ?? "");
    const avatarKey = sessionAgent?.key ?? sessionAgentKey ?? "agent";
    return (
        <div className="flex min-w-0 items-center">
            <span
                title={t("composer.agentFixed")}
                className="inline-flex min-w-0 cursor-default select-none items-center gap-1.5 rounded-md px-[7px] py-[2px] text-[12.5px] font-medium text-weak-strong"
            >
                <AgentAvatar agentKey={avatarKey} name={agentLabel || "?"} />
                <span className="min-w-0 truncate">@{agentLabel}</span>
            </span>
            {sessionProjectName ? (
                <>
                    <span
                        aria-hidden
                        className="mx-[7px] ml-[5px] h-3.5 w-px shrink-0 bg-border"
                    />
                    <span
                        title={sessionProjectName}
                        className="inline-flex min-w-0 cursor-default select-none items-center gap-[5px] rounded-md px-[7px] py-[2px] text-[12.5px] text-weak-strong"
                    >
                        <Folder
                            aria-hidden
                            className="block size-3 shrink-0 opacity-60"
                        />
                        <span className="max-w-50 truncate">
                            {sessionProjectName}
                        </span>
                    </span>
                </>
            ) : null}
        </div>
    );
}
