// @vitest-environment jsdom

import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useTodoStore } from "../../stores/todo-store";
import { TodoProgressPanel } from "./todo-progress-panel";

vi.mock("react-i18next", () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(() => {
    useTodoStore.getState().clear();
});

describe("TodoProgressPanel", () => {
    it("renders while work is outstanding", () => {
        useTodoStore.getState().setActive({
            todos: [
                { content: "step one", status: "completed" },
                { content: "step two", status: "in_progress" },
            ],
        });
        const { container } = render(<TodoProgressPanel />);

        expect(container.textContent ?? "").toContain("step two");
    });

    it("hides once every item is finished", () => {
        useTodoStore.getState().setActive({
            todos: [
                { content: "step one", status: "completed" },
                { content: "step two", status: "cancelled" },
            ],
        });
        const { container } = render(<TodoProgressPanel />);

        expect(container.firstChild).toBeNull();
    });
});
