// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { FC } from "react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "../../i18n";
import { AskUserTool } from "./ask-user-tool";

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const Ask = AskUserTool as unknown as FC<{
    args: unknown;
    resume: (payload: unknown) => void;
}>;

const args = {
    questions: [
        {
            id: "q1",
            header: "操作",
            question: "角色的操作方式用哪一种?",
            input_type: "select",
            options: [
                { label: "单键跳跃", description: "上手最快" },
                { label: "跳跃 + 下滑", description: "经典跑酷手感" },
            ],
            required: true,
        },
    ],
};

beforeAll(async () => {
    await i18n.changeLanguage("zh-CN");
});

beforeEach(() => {
    cleanup();
});

afterEach(() => {
    cleanup();
});

describe("AskUserTool", () => {
    it("renders numbered option rows and submits the picked label", () => {
        const resume = vi.fn();
        render(<Ask args={args} resume={resume} />);

        expect(screen.getByText("角色的操作方式用哪一种?")).toBeTruthy();
        expect(screen.queryByText(/☑|☐/)).toBeNull();

        fireEvent.click(screen.getByText("跳跃 + 下滑"));
        fireEvent.click(screen.getByText("提交"));

        expect(resume).toHaveBeenCalledWith(
            expect.stringContaining("A: 跳跃 + 下滑"),
        );
    });

    it("close button cancels via the existing cancelled payload", () => {
        const resume = vi.fn();
        render(<Ask args={args} resume={resume} />);

        fireEvent.click(screen.getByLabelText("取消"));

        expect(resume).toHaveBeenCalledWith(
            expect.stringContaining("A: [cancelled by user]"),
        );
    });
});
