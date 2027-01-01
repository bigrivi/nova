// @vitest-environment jsdom
//
// ThinkingIndicator, tested against the duplication it replaced.
//
// The retry notice used to render as a separate banner below the messages while
// the running-message dots stayed up: two dot animations with a gap between
// them. Now the retry line renders in the indicator slot itself, so this pins
// both halves: dots alone when idle, the retry line in the same slot when
// retrying.

import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useReasoningStore } from "../../stores/reasoning-store";
import { ReasoningChainGroup, ThinkingIndicator } from "./reasoning";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({
        t: (key: string, vars?: Record<string, unknown>) =>
            vars?.attempt != null ? `${key}:${vars.attempt}` : key,
    }),
}));

vi.mock("@assistant-ui/react", async (importOriginal) => {
    const actual =
        await importOriginal<typeof import("@assistant-ui/react")>();
    return { ...actual, useAuiState: () => false };
});

function spinner(container: HTMLElement): SVGElement | null {
    return container.querySelector("svg");
}

function retryLine(container: HTMLElement): HTMLElement | null {
    return container.querySelector("span.min-w-0");
}

beforeEach(() => {
    useReasoningStore.setState({ retry: null });
});

describe("ThinkingIndicator", () => {
    it("shows the spinner line with label and interrupt hint when idle", () => {
        const { container } = render(<ThinkingIndicator />);

        expect(spinner(container)?.className.baseVal ?? "").toContain(
            "animate-spin",
        );
        expect(container.textContent ?? "").toContain("reasoning.thinking");
        expect(container.textContent ?? "").toContain(
            "reasoning.escToInterrupt",
        );
        expect(retryLine(container)).toBeNull();
    });

    it("shows the retry line in the same slot when retrying", () => {
        useReasoningStore.setState({
            retry: {
                attempt: 2,
                total: 6,
                reason: "Endpoint is unavailable.",
            },
        });
        const { container } = render(<ThinkingIndicator />);

        // The retry reuses the spinner slot and shares the retry's waiting
        // color instead of staying grey next to amber text.
        expect(spinner(container)?.getAttribute("class") ?? "").toContain(
            "text-[#A5750F]",
        );
        const line = retryLine(container);
        expect(line?.textContent).toContain("retryDue");
        expect(line?.textContent).toContain("2");
        expect(line?.textContent).toContain("Endpoint is unavailable.");
    });

    it("omits the reason separator when the retry carries no reason", () => {
        useReasoningStore.setState({ retry: { attempt: 1, total: 6, reason: "" } });
        const { container } = render(<ThinkingIndicator />);

        expect(retryLine(container)?.textContent).not.toContain("· ·");
    });
});

describe("ReasoningChainGroup running header", () => {
    it("names the in-flight tool instead of the generic thinking label", () => {
        const { container } = render(
            <ReasoningChainGroup
                status={{ type: "running" }}
                activeToolName="shell"
            >
                <div>blocks</div>
            </ReasoningChainGroup>,
        );

        expect(container.textContent ?? "").toContain("reasoning.runningTool");
    });
});

describe("ReasoningChainGroup header counts", () => {
    it("shows the thinking count before the tool call count", () => {
        const { container } = render(
            <ReasoningChainGroup
                status={{ type: "complete" }}
                toolCount={2}
                thinkingCount={2}
                elapsedMs={396}
            >
                <div>blocks</div>
            </ReasoningChainGroup>,
        );

        const text = container.textContent ?? "";
        const thinkingsAt = text.indexOf("thinking steps");
        const toolsAt = text.indexOf("tool calls");
        expect(thinkingsAt).toBeGreaterThanOrEqual(0);
        expect(toolsAt).toBeGreaterThan(thinkingsAt);
    });

    it("shows the thinking count alone when there are no tool calls", () => {
        const { container } = render(
            <ReasoningChainGroup
                status={{ type: "complete" }}
                toolCount={0}
                thinkingCount={3}
                elapsedMs={120}
            >
                <div>blocks</div>
            </ReasoningChainGroup>,
        );

        const text = container.textContent ?? "";
        expect(text).toContain("thinking steps");
        expect(text).not.toContain("tool calls");
    });
});
