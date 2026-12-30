import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import {
    ModelSelectorContent,
    ModelSelectorEffort,
    ModelSelectorEmpty,
    ModelSelectorGroup,
    ModelSelectorItem,
    ModelSelectorList,
    ModelSelectorRoot,
    ModelSelectorSearch,
    ModelSelectorSeparator,
    ModelSelectorTrigger,
    ModelSelectorValue,
    type ModelOption,
} from "./elements/model-selector";

import type { NovaModelRecord } from "../../types/nova";

type ModelSelectorProps = {
    models: NovaModelRecord[];
    /** The same models in selector shape; built once by the model config hook. */
    options: ModelOption[];
    selectedModelId: string | null;
    onSelect: (modelId: string) => void;
    /** Current reasoning level; kept across model switches. */
    effort: string | null;
    onEffortChange: (effort: string) => void;
};

type ModelGroup = {
    provider: string;
    providerName: string;
    models: NovaModelRecord[];
};

function bareModelName(name: string, record?: NovaModelRecord): string {
    if (!record) {
        return name;
    }
    for (const suffix of [
        ` · ${record.provider_name}`,
        ` · ${record.provider}`,
    ]) {
        if (suffix.length > 3 && name.endsWith(suffix)) {
            return name.slice(0, -suffix.length);
        }
    }
    // User-authored labels embed the gateway brand (e.g. "… · WorkBuddy AI")
    // which need not equal provider_name/provider, so strip any trailing
    // " · …" segment as the provider part.
    const sep = name.lastIndexOf(" · ");
    return sep > 0 && name.slice(sep + 3).trim() ? name.slice(0, sep) : name;
}

function groupModels(models: NovaModelRecord[]): ModelGroup[] {
    const groups = new Map<string, ModelGroup>();

    for (const model of models) {
        const existing = groups.get(model.provider);
        if (existing) {
            existing.models.push(model);
            continue;
        }

        groups.set(model.provider, {
            provider: model.provider,
            providerName: model.provider_name,
            models: [model],
        });
    }

    return [...groups.values()];
}

export function ModelSelector({
    models,
    options,
    selectedModelId,
    onSelect,
    effort,
    onEffortChange,
}: ModelSelectorProps) {
    const { t } = useTranslation();
    const selectId = "nova-model-select";
    const groupedModels = useMemo(() => groupModels(models), [models]);
    const selectedModel = models.find((model) => model.id === selectedModelId);
    // The trigger shows the bare model name; the provider moves to the
    // dropdown item detail so the information stays one click away.
    const displayOptions = useMemo<ModelOption[]>(
        () =>
            options.map((option) => {
                const record = models.find((model) => model.id === option.id);
                if (!record) {
                    return option;
                }
                return {
                    ...option,
                    name: bareModelName(option.name, record),
                    description: option.description ?? record.provider_name,
                };
            }),
        [models, options],
    );

    function toModelOption(model: NovaModelRecord): ModelOption {
        return (
            displayOptions.find((option) => option.id === model.id) ?? {
                id: model.id,
                name: bareModelName(model.label, model),
                description: model.provider_name,
            }
        );
    }

    return (
        <div className="flex min-w-0 items-center gap-2">
            <label className="sr-only" htmlFor={selectId}>
                {t("modelSelector.activeModel")}
            </label>
            <ModelSelectorRoot
                models={displayOptions}
                value={selectedModelId ?? undefined}
                onValueChange={onSelect}
                effort={effort ?? undefined}
                onEffortChange={onEffortChange}
            >
                <ModelSelectorTrigger
                    id={selectId}
                    aria-label={t("modelSelector.activeModel")}
                    title={
                        selectedModel?.label ||
                        t("modelSelector.noModelsAvailable")
                    }
                    size="sm"
                    className="h-8 w-auto min-w-0 gap-1.5 rounded-full border-0 bg-transparent px-2.5 text-[11px] font-medium text-foreground shadow-none hover:bg-muted/60 hover:text-primary focus:bg-accent/60 focus:text-primary"
                >
                    <ModelSelectorValue
                        placeholder={t("modelSelector.noModelsAvailable")}
                    />
                </ModelSelectorTrigger>
                <ModelSelectorContent
                    align="end"
                    searchable
                    className="max-w-[calc(100vw-2rem)]"
                >
                    <ModelSelectorSearch
                        placeholder={t("modelSelector.searchModels")}
                    />
                    <ModelSelectorList>
                        <ModelSelectorEmpty>
                            {t("modelSelector.noMatchingModels")}
                        </ModelSelectorEmpty>
                        {groupedModels.flatMap((group, index) => {
                            const parts = [
                                <ModelSelectorGroup
                                    key={group.provider}
                                    heading={group.providerName}
                                >
                                    {group.models.map((model) => (
                                        <ModelSelectorItem
                                            key={model.id}
                                            model={toModelOption(model)}
                                        />
                                    ))}
                                </ModelSelectorGroup>,
                            ];
                            if (index < groupedModels.length - 1) {
                                parts.push(
                                    <ModelSelectorSeparator
                                        key={`${group.provider}-separator`}
                                    />,
                                );
                            }
                            return parts;
                        })}
                    </ModelSelectorList>
                    <ModelSelectorEffort
                        label={t("modelSelector.reasoningEffort")}
                    />
                </ModelSelectorContent>
            </ModelSelectorRoot>
        </div>
    );
}
