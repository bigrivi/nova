// The five schedule endpoints: URL, method, body and response shape each.
import { afterEach, describe, expect, it, vi } from "vitest";

import type { NovaMessageRecord, NovaScheduleJob } from "../types/nova";
import {
    createAgent,
    createSchedule,
    deleteSchedule,
    importAgent,
    listAgents,
    listMessagesPage,
    listSchedules,
    runScheduleNow,
    updateSchedule,
} from "./nova-api";

function job(overrides: Partial<NovaScheduleJob> = {}): NovaScheduleJob {
    return {
        id: "job-1",
        name: "Morning brief",
        prompt: "Summarize",
        kind: "cron",
        cron_expr: "0 9 * * *",
        interval_minutes: null,
        run_at: "",
        enabled: true,
        session_id: "s1",
        agent_key: "main",
        next_run_at: null,
        last_run_at: null,
        last_status: "",
        last_error: "",
        created_at: 1761000000,
        ...overrides,
    };
}

function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
    });
}

function stubFetch(response: Response) {
    const fetchMock = vi.fn(
        async (_url: string, _init?: RequestInit) => response,
    );
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
}

afterEach(() => {
    vi.unstubAllGlobals();
});

describe("schedule api", () => {
    it("lists schedules with a GET", async () => {
        const fetchMock = stubFetch(jsonResponse({ schedules: [job()] }));

        await expect(listSchedules()).resolves.toEqual([job()]);

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/schedules");
        expect(init).not.toHaveProperty("method");
    });

    it("creates a schedule with a POST body", async () => {
        const payload = {
            name: "Morning brief",
            prompt: "Summarize",
            kind: "cron" as const,
            session_id: "s1",
            cron_expr: "0 9 * * *",
        };
        const fetchMock = stubFetch(jsonResponse({ schedule: job() }));

        await expect(createSchedule(payload)).resolves.toEqual(job());

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/schedules");
        expect(init).toMatchObject({ method: "POST" });
        expect(JSON.parse(String(init?.body))).toEqual(payload);
    });

    it("updates a schedule with a PATCH to the encoded id", async () => {
        const updated = job({ enabled: false });
        const fetchMock = stubFetch(jsonResponse({ schedule: updated }));

        await expect(
            updateSchedule("job/1", { enabled: false }),
        ).resolves.toEqual(updated);

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/schedules/job%2F1");
        expect(init).toMatchObject({ method: "PATCH" });
        expect(JSON.parse(String(init?.body))).toEqual({
            enabled: false,
        });
    });

    it("deletes a schedule with a DELETE", async () => {
        const fetchMock = stubFetch(new Response(null, { status: 204 }));

        await expect(deleteSchedule("job-1")).resolves.toBeUndefined();

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/schedules/job-1");
        expect(init).toMatchObject({ method: "DELETE" });
    });

    it("triggers a run with a POST and returns the task id", async () => {
        const fetchMock = stubFetch(
            jsonResponse({ ok: true, task_id: "task-1" }),
        );

        await expect(runScheduleNow("job-1")).resolves.toBe("task-1");

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/schedules/job-1/run");
        expect(init).toMatchObject({ method: "POST" });
    });
});

describe("agent api workspace scope", () => {
    it("lists agents for a workspace", async () => {
        const fetchMock = stubFetch(jsonResponse({ items: [] }));

        await listAgents("/repo with space");

        const [url] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/agents?workspace_dir=%2Frepo%20with%20space");
    });

    it("passes project scope and workspace when creating an agent", async () => {
        const fetchMock = stubFetch(
            jsonResponse({
                key: "repo-helper",
                name: "Repo helper",
                description: "",
                model: "m",
                provider: "p",
                created_at: 1,
                updated_at: 1,
            }),
        );

        await createAgent(
            {
                key: "repo-helper",
                name: "Repo helper",
                provider: "p",
                model: "m",
                mode: "subagent",
            },
            { scope: "project", workspaceDir: "/repo" },
        );

        const [url, init] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/agents?scope=project&workspace_dir=%2Frepo");
        expect(init).toMatchObject({ method: "POST" });
    });

    it("passes scope and workspace on import", async () => {
        const fetchMock = stubFetch(
            jsonResponse({
                agent: {
                    key: "x",
                    name: "X",
                    description: "",
                    model: "",
                    provider: "",
                    created_at: 1,
                    updated_at: 1,
                },
                warnings: [],
            }),
        );

        await importAgent("---\nname: X\n---\n", {
            key: "x",
            scope: "project",
            workspaceDir: "/repo",
        });

        const [url] = fetchMock.mock.calls[0];
        expect(url).toBe(
            "/api/agents/import?scope=project&workspace_dir=%2Frepo",
        );
    });
});

function messageRecord(id: string): NovaMessageRecord {
    return {
        id,
        session_id: "s1",
        role: "user",
        content: `text-${id}`,
        tool_call_id: null,
        tool_calls: [],
        time_created: 1000,
    };
}

describe("messages page api", () => {
    it("requests the newest page with limit and parses cursor", async () => {
        const fetchMock = stubFetch(
            jsonResponse({
                items: [messageRecord("m2"), messageRecord("m3")],
                cursor: { previous: "m2", next: null },
            }),
        );

        const page = await listMessagesPage("sess 1", { limit: 50 });

        expect(fetchMock).toHaveBeenCalledTimes(1);
        const [url] = fetchMock.mock.calls[0];
        expect(url).toBe("/api/sessions/sess%201/messages?limit=50");
        expect(page.items.map((item) => item.id)).toEqual(["m2", "m3"]);
        expect(page.cursor).toEqual({ previous: "m2", next: null });
    });

    it("passes before through URL-encoded for older pages", async () => {
        const fetchMock = stubFetch(
            jsonResponse({
                items: [messageRecord("m1")],
                cursor: { previous: null, next: null },
            }),
        );

        const page = await listMessagesPage("s1", {
            limit: 50,
            before: "m/1",
        });

        const [url] = fetchMock.mock.calls[0];
        expect(url).toBe(
            "/api/sessions/s1/messages?limit=50&before=m%2F1",
        );
        expect(page.cursor).toEqual({ previous: null, next: null });
    });

    it("parses a null cursor", async () => {
        stubFetch(jsonResponse({ items: [], cursor: null }));

        await expect(listMessagesPage("s1", { limit: 50 })).resolves.toEqual(
            { items: [], cursor: null },
        );
    });
});
