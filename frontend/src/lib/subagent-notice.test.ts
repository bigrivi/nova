import { describe, expect, it } from "vitest";

import { parseSubagentNotice, parseSubagentReport } from "./subagent-notice";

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

describe("parseSubagentReport", () => {
    it("parses the legacy colon form, preserving a multiline body", () => {
        expect(
            parseSubagentReport(
                "[subagent-report 6b21cf8a]: found the bug\nand a second line",
            ),
        ).toEqual({
            target: "",
            reportId: "6b21cf8a",
            title: "",
            body: "found the bug\nand a second line",
        });
    });

    it("trims one leading space from the legacy body", () => {
        expect(
            parseSubagentReport("[subagent-report 6b21cf8a]:  spaced")?.body,
        ).toBe(" spaced");
    });

    it("parses the new form with a Chinese title on the header line", () => {
        expect(
            parseSubagentReport(
                "[subagent-report explorer 6b21cf8a] 架构与请求链路地图\nbody",
            ),
        ).toEqual({
            target: "explorer",
            reportId: "6b21cf8a",
            title: "架构与请求链路地图",
            body: "body",
        });
    });

    it("parses the new form without a title", () => {
        expect(
            parseSubagentReport("[subagent-report explorer 6b21cf8a]\nbody"),
        ).toEqual({
            target: "explorer",
            reportId: "6b21cf8a",
            title: "",
            body: "body",
        });
    });

    it("treats a single non-id token as the target", () => {
        expect(
            parseSubagentReport("[subagent-report explorer]\nbody"),
        ).toEqual({
            target: "explorer",
            reportId: "",
            title: "",
            body: "body",
        });
    });

    it("rejects ordinary text", () => {
        expect(parseSubagentReport("hello")).toBeNull();
    });

    it("rejects a header that is not at the start", () => {
        expect(
            parseSubagentReport(
                "prefix [subagent-report explorer 6b21cf8a]\nbody",
            ),
        ).toBeNull();
    });

    it("does not swallow body lines into the title and strips leading blank lines", () => {
        const report = parseSubagentReport(
            "[subagent-report explorer 6b21cf8a] Title Here\n\nfirst body line\nsecond line",
        );
        expect(report?.title).toBe("Title Here");
        expect(report?.title).not.toContain("\n");
        expect(report?.body).toBe("first body line\nsecond line");
    });
});
