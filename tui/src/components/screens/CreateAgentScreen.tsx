/** Create Agent screen: key → name → description → mode → create. */
import { useRef, useState } from "react";
import { useKeyboard } from "@opentui/react";
import type { InputRenderable } from "@opentui/core";
import { createAgent } from "../../api/nova-api.ts";
import type { NovaAgentCreateRequest } from "../../api/types.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useTheme } from "../../context/theme.tsx";
import { ScreenPanel } from "./ScreenPanel.tsx";

const FIELDS = [
    { key: "key", label: "Agent key (3-32 chars: [a-z0-9-])", required: true },
    { key: "name", label: "Display name", required: true },
    { key: "description", label: "Description (optional)", required: false },
] as const;

type FieldKey = (typeof FIELDS)[number]["key"];
type Values = Record<FieldKey, string>;
type AgentMode = NonNullable<NovaAgentCreateRequest["mode"]>;

const MODE_OPTIONS: {
    value: AgentMode;
    label: string;
    hint: string;
}[] = [
    {
        value: "primary",
        label: "Primary agent",
        hint: "Chattable top-level agent.",
    },
    {
        value: "subagent",
        label: "Sub-agent",
        hint: "Delegate worker with full permissions.",
    },
];

export function CreateAgentScreen() {
    const theme = useTheme();
    const [step, setStep] = useState(0);
    const [values, setValues] = useState<Values>({
        key: "",
        name: "",
        description: "",
    });
    const [error, setError] = useState("");
    const [modeIndex, setModeIndex] = useState(0);
    const inputRef = useRef<InputRenderable>(null);

    const pickingMode = step === FIELDS.length;
    // The render below only reaches `field` when the step is still an input one.
    const field = FIELDS[step]!;
    const mode = MODE_OPTIONS[modeIndex]!.value;

    function moveMode(delta: number): void {
        setModeIndex((index) =>
            Math.min(Math.max(index + delta, 0), MODE_OPTIONS.length - 1),
        );
    }

    async function submit(valuesToUse: Values, agentMode: AgentMode): Promise<void> {
        if (!valuesToUse.key || !valuesToUse.name) {
            return;
        }
        useScreenStore.getState().close();
        try {
            await createAgent({
                key: valuesToUse.key,
                name: valuesToUse.name,
                description: valuesToUse.description,
                mode: agentMode,
                ...(agentMode === "subagent" ? { posture: "full" } : {}),
            });
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        }
    }

    useKeyboard((key) => {
        if (key.name === "escape") {
            useScreenStore.getState().close();
            return;
        }
        if (!pickingMode) {
            return;
        }
        if (key.name === "up") {
            moveMode(-1);
            return;
        }
        if (key.name === "down") {
            moveMode(1);
            return;
        }
        if (key.name === "return" || key.name === "enter") {
            void submit(values, mode);
        }
    });

    if (pickingMode) {
        return (
            <ScreenPanel width="60%">
                <text fg={theme.primary.muted}>Create Agent — Mode</text>
                <box flexDirection="column">
                    {MODE_OPTIONS.map((option, index) => {
                        const active = index === modeIndex;
                        return (
                            <text
                                key={option.value}
                                fg={
                                    active
                                        ? theme.primary.base
                                        : theme.text.base
                                }
                                content={`${active ? ">" : " "} ${option.label}`}
                            />
                        );
                    })}
                </box>
                <text fg={theme.text.muted} content={MODE_OPTIONS[modeIndex]!.hint} />
                <text
                    fg={theme.text.muted}
                    content="up/down changes • enter creates • esc cancels"
                />
                {error ? <text fg={theme.feedback.error} content={error} /> : null}
            </ScreenPanel>
        );
    }

    return (
        <ScreenPanel width="60%">
            <text fg={theme.primary.muted}>Create Agent — {field.label}</text>
            <input
                ref={inputRef}
                flexGrow={1}
                focused
                placeholder={
                    field.key === "key"
                        ? "my-agent"
                        : field.key === "name"
                          ? "My Agent"
                          : "(optional)"
                }
                placeholderColor={theme.text.faint}
                textColor={theme.text.base}
                focusedTextColor={theme.text.base}
                onSubmit={() => {
                    const value = inputRef.current?.value ?? "";
                    const next: Values = { ...values, [field.key]: value };
                    setValues(next);
                    if (field.required && !value.trim()) {
                        return;
                    }
                    if (step < FIELDS.length - 1) {
                        inputRef.current?.clear();
                        setStep(step + 1);
                        return;
                    }
                    // Blur so the input does not swallow the mode list's keys.
                    inputRef.current?.blur();
                    setStep(FIELDS.length);
                }}
            />
            {error ? <text fg={theme.feedback.error} content={error} /> : null}
            <text fg={theme.text.muted}>
                {step + 1}/{FIELDS.length + 1} • enter next • esc cancel
            </text>
        </ScreenPanel>
    );
}
