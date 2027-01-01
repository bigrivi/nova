// @vitest-environment jsdom

import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { usePlanStore } from "../../stores/plan-store";
import { PlanProgressPanel } from "./plan-progress-panel";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
    usePlanStore.getState().clear();
});

describe("PlanProgressPanel", () => {
    it("renders steps while a plan is in progress", () => {
        usePlanStore.getState().setPlan({
            goal: "Ship the panel",
            steps: [
                { id: "1", content: "step one", status: "done" },
                { id: "2", content: "step two", status: "in_progress" },
            ],
        });
        const { container } = render(<PlanProgressPanel />);

        const text = container.textContent ?? "";
        expect(text).toContain("Ship the panel");
        expect(text).toContain("step two");
    });

    it("renders the title fallback when there is no goal", () => {
        usePlanStore.getState().setPlan({
            goal: "",
            steps: [{ id: "1", content: "step one", status: "pending" }],
        });
        const { container } = render(<PlanProgressPanel />);

        expect(container.textContent ?? "").toContain("plan.title");
    });

    it("hides once every step is settled", () => {
        usePlanStore.getState().setPlan({
            goal: "Done",
            steps: [
                { id: "1", content: "one", status: "done" },
                { id: "2", content: "two", status: "cancelled" },
            ],
        });
        const { container } = render(<PlanProgressPanel />);

        expect(container.firstChild).toBeNull();
    });

    it("hides when there is no plan or no steps", () => {
        const first = render(<PlanProgressPanel />);
        expect(first.container.firstChild).toBeNull();

        usePlanStore.getState().setPlan({ goal: "empty", steps: [] });
        const second = render(<PlanProgressPanel />);
        expect(second.container.firstChild).toBeNull();
    });
});
