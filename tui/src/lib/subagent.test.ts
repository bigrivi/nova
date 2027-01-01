import { describe, expect, test } from "bun:test";
import { parseSubagentNotice, parseSubagentReport } from "./subagent.ts";

describe("parseSubagentNotice", () => {
    test("parses a done report", () => {
        expect(
            parseSubagentNotice("[subagent:explorer status=done]\nbody"),
        ).toEqual({ target: "explorer", status: "done", task: "" });
    });

    test("parses an error report", () => {
        expect(
            parseSubagentNotice("[subagent:explorer status=error]\nboom"),
        ).toEqual({ target: "explorer", status: "error", task: "" });
    });

    test("parses a done report with a task title", () => {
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

    test("parses an error report with a task title", () => {
        expect(
            parseSubagentNotice(
                "[subagent:explorer status=error] 修复登录失败\nboom",
            ),
        ).toEqual({
            target: "explorer",
            status: "error",
            task: "修复登录失败",
        });
    });

    test("preserves spaces and quotes in the task title", () => {
        expect(
            parseSubagentNotice(
                '[subagent:explorer status=done]\tMap the "request" path in detail\nbody',
            ),
        ).toEqual({
            target: "explorer",
            status: "done",
            task: 'Map the "request" path in detail',
        });
    });

    test("trims the task title", () => {
        expect(
            parseSubagentNotice(
                "[subagent:explorer status=done]  Map requests  \nbody",
            ),
        ).toEqual({ target: "explorer", status: "done", task: "Map requests" });
    });

    test("does not spill the task title into the body line", () => {
        expect(
            parseSubagentNotice(
                "[subagent:explorer status=done] Map requests\nline one\nline two",
            ),
        ).toEqual({
            target: "explorer",
            status: "done",
            task: "Map requests",
        });
    });

    test("does not consume the first body line when there is no title", () => {
        expect(
            parseSubagentNotice("[subagent:coder status=done]\nline one"),
        ).toEqual({ target: "coder", status: "done", task: "" });
    });

    test("ignores the body", () => {
        const notice = parseSubagentNotice(
            "[subagent:coder status=done]\nline one\nline two",
        );
        expect(notice).toEqual({ target: "coder", status: "done", task: "" });
    });

    test("rejects a missing target", () => {
        expect(parseSubagentNotice("[subagent: status=done]\nx")).toBeNull();
    });

    test("rejects a missing target with a title", () => {
        expect(
            parseSubagentNotice("[subagent: status=done] Some task\nx"),
        ).toBeNull();
    });

    test("rejects ordinary text", () => {
        expect(parseSubagentNotice("hello")).toBeNull();
    });

    test("rejects ordinary text that looks like a title", () => {
        expect(parseSubagentNotice("Some task\nbody")).toBeNull();
    });

    test("rejects a header that is not at the start", () => {
        expect(
            parseSubagentNotice("prefix [subagent:explorer status=done]"),
        ).toBeNull();
    });

    test("rejects a titled header that is not at the start", () => {
        expect(
            parseSubagentNotice(
                "prefix [subagent:explorer status=done] Map requests\nbody",
            ),
        ).toBeNull();
    });
});

describe("parseSubagentReport", () => {
    test("parses the legacy colon form", () => {
        expect(
            parseSubagentReport("[subagent-report 6b21cf8a]: Milestone reached\nbody"),
        ).toEqual({ target: "", reportId: "6b21cf8a", title: "" });
    });

    test("parses the new form with a title", () => {
        expect(
            parseSubagentReport(
                "[subagent-report explorer 6b21cf8a] Map requests\nbody",
            ),
        ).toEqual({
            target: "explorer",
            reportId: "6b21cf8a",
            title: "Map requests",
        });
    });

    test("parses the new form with a Chinese title", () => {
        expect(
            parseSubagentReport(
                "[subagent-report explorer 6b21cf8a] 架构与请求链路地图\nbody",
            ),
        ).toEqual({
            target: "explorer",
            reportId: "6b21cf8a",
            title: "架构与请求链路地图",
        });
    });

    test("parses the new form without a title", () => {
        expect(
            parseSubagentReport("[subagent-report explorer 6b21cf8a]\nbody"),
        ).toEqual({ target: "explorer", reportId: "6b21cf8a", title: "" });
    });

    test("single hex token is the report id only", () => {
        expect(
            parseSubagentReport("[subagent-report 6b21cf8a] Map requests\nbody"),
        ).toEqual({
            target: "",
            reportId: "6b21cf8a",
            title: "Map requests",
        });
    });

    test("single non-hex token is the target only", () => {
        expect(
            parseSubagentReport("[subagent-report explorer] Map requests\nbody"),
        ).toEqual({ target: "explorer", reportId: "", title: "Map requests" });
    });

    test("rejects ordinary text", () => {
        expect(parseSubagentReport("hello")).toBeNull();
        expect(
            parseSubagentReport("[subagent:explorer status=done]\nbody"),
        ).toBeNull();
    });

    test("rejects a header that is not at the start", () => {
        expect(
            parseSubagentReport(
                "prefix [subagent-report explorer 6b21cf8a] Map requests\nbody",
            ),
        ).toBeNull();
        expect(
            parseSubagentReport("prefix [subagent-report 6b21cf8a]: body"),
        ).toBeNull();
    });
});
