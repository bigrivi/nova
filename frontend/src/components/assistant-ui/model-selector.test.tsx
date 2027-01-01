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

// The trigger shows the full label verbatim, including any provider
// segment after " · " — no bare-model-name stripping.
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
    it("shows the full label verbatim, including the provider segment", () => {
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

        expect(container.textContent).toContain(
            "Deepseek-V4.1-Flash · WorkBuddy AI",
        );
        expect(container.textContent).toContain("High");
        // The trigger itself carries no tooltip; overflow tooltips live on
        // the dropdown item names.",
        expect(
            container.querySelector('[data-slot="tooltip-trigger"]'),
        ).toBeNull();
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
