import { describe, expect, it } from "vitest";

import { parseSubagentNotice } from "./subagent-notice";

describe("parseSubagentNotice", () => {
    it("parses a legacy done report without a task title", () => {
        expect(
            parseSubagentNotice("[subagent:explorer status=done]\nbody"),
        ).toEqual({ target: "explorer", status: "done", task: "" });
    });

    it("parses a legacy error report without a task title", () => {
        expect(
            parseSubagentNotice("[subagent:explorer status=error]\nboom"),
        ).toEqual({ target: "explorer", status: "error", task: "" });
    });

    it("parses a task title on the header line", () => {
        expect(
            parseSubagentNotice(
                "[subagent:explorer status=done] 架构与请求链路地图\nbody",
            ),
        ).toEqual({
            target: "explorer",
            status: "done",
            task: "架构与请求链路地图",
        });
    });

    it("preserves quotes and other punctuation in the task title", () => {
        expect(
            parseSubagentNotice(
                '[subagent:coder status=done] Fix "the bug" now\nbody',
            )?.task,
        ).toBe('Fix "the bug" now');
    });

    it("trims surrounding spaces and tabs from the task title", () => {
        expect(
            parseSubagentNotice(
                "[subagent:coder status=done] \t  Title Here \t \nbody",
            )?.task,
        ).toBe("Title Here");
    });

    it("does not swallow the first body line into the task title", () => {
        const legacy = parseSubagentNotice(
            "[subagent:coder status=done]\nfirst body line\nsecond line",
        );
        expect(legacy?.task).toBe("");

        const titled = parseSubagentNotice(
            "[subagent:coder status=done] Title Here\nfirst body line",
        );
        expect(titled?.task).toBe("Title Here");
        expect(titled?.task).not.toContain("\n");
        expect(titled?.task).not.toContain("first body line");
    });

    it("rejects a missing target", () => {
        expect(parseSubagentNotice("[subagent: status=done]\nx")).toBeNull();
    });

    it("rejects a status that is neither done nor error", () => {
        expect(
            parseSubagentNotice("[subagent:coder status=running]\nx"),
        ).toBeNull();
    });

    it("rejects ordinary text", () => {
        expect(parseSubagentNotice("hello")).toBeNull();
    });

    it("rejects a header that is not at the start", () => {
        expect(
            parseSubagentNotice("prefix [subagent:explorer status=done]"),
        ).toBeNull();
    });
});
