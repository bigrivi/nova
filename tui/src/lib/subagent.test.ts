import { describe, expect, test } from "bun:test";
import { parseSubagentNotice } from "./subagent.ts";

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
