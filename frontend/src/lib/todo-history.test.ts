import { describe, expect, it } from "vitest";

import type { NovaMessageRecord } from "../types/nova";
import { lastTodoWriteArgs } from "./todo-history";

function record(toolCalls: NovaMessageRecord["tool_calls"]): NovaMessageRecord {
    return {
        id: "m",
        session_id: "s",
        role: "assistant",
        content: "",
        tool_call_id: null,
        tool_calls: toolCalls,
        time_created: 1,
    };
}

describe("lastTodoWriteArgs", () => {
    it("returns the payload of the newest todo_write call", () => {
        const records = [
            record([{ id: "1", name: "todo_write", arguments: '{"todos":[{"content":"old","status":"pending"}]}' }]),
            record([{ id: "2", name: "todo_write", arguments: '{"todos":[{"content":"new","status":"in_progress"}]}' }]),
        ];
        expect(lastTodoWriteArgs(records)).toEqual({
            todos: [{ content: "new", status: "in_progress" }],
        });
    });

    it("ignores other tools and empty history", () => {
        expect(lastTodoWriteArgs([])).toBeNull();
        expect(
            lastTodoWriteArgs([record([{ id: "1", name: "shell", arguments: "{}" }])]),
        ).toBeNull();
    });

    it("returns an already-parsed object payload as-is", () => {
        expect(
            lastTodoWriteArgs([
                record([{ id: "1", name: "todo_write", arguments: { todos: [] } }]),
            ]),
        ).toEqual({ todos: [] });
    });
});
