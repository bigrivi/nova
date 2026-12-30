// @vitest-environment jsdom

import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { NovaModelRecord } from "../../types/nova";
import type { ModelOption } from "./elements/model-selector";
import { ModelSelector } from "./model-selector";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({
        t: (key: string) => key,
    }),
}));

// The user's label embeds the gateway brand, which matches neither the
// provider key nor provider_name ("magpie") — the trigger must still
// show only the bare model name.
const RECORD: NovaModelRecord = {
    id: "magpie:workbuddy-ai/deepseek-v4.1-flash",
    provider: "magpie",
    provider_name: "magpie",
    model: "workbuddy-ai/deepseek-v4.1-flash",
    label: "Deepseek-V4.1-Flash · WorkBuddy AI",
    tools: true,
    efforts: ["high"],
};

const OPTION: ModelOption = {
    id: RECORD.id,
    name: RECORD.label,
    efforts: [{ id: "high", name: "high" }],
};

describe("ModelSelector trigger", () => {
    it("strips a provider suffix that matches neither provider_name nor provider", () => {
        const { container } = render(
            <ModelSelector
                models={[RECORD]}
                options={[OPTION]}
                selectedModelId={RECORD.id}
                onSelect={() => undefined}
                effort="high"
                onEffortChange={() => undefined}
            />,
        );

        expect(container.textContent).toContain("Deepseek-V4.1-Flash");
        expect(container.textContent).toContain("High");
        expect(container.textContent).not.toContain("WorkBuddy AI");
        expect(container.textContent).not.toContain("magpie");
    });

    it("leaves a name without a provider suffix untouched", () => {
        const record = { ...RECORD, label: "Muse Spark 1.3 Contributor Free" };
        const { container } = render(
            <ModelSelector
                models={[record]}
                options={[{ ...OPTION, name: record.label }]}
                selectedModelId={record.id}
                onSelect={() => undefined}
                effort="high"
                onEffortChange={() => undefined}
            />,
        );

        expect(container.textContent).toContain(
            "Muse Spark 1.3 Contributor Free",
        );
    });
});
