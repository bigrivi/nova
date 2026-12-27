// @vitest-environment jsdom

import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { listAgents } from "../../lib/nova-api";
import type { NovaAgent } from "../../types/nova";
import { useAgentSelection } from "./useAgentSelection";

vi.mock("../../lib/nova-api", () => ({
    listAgents: vi.fn(),
}));

const listAgentsMock = vi.mocked(listAgents);

function agent(key: string, kind: "main" | "sub" = "main"): NovaAgent {
    return {
        key,
        name: key,
        description: "",
        model: "",
        provider: "",
        tools: null,
        parents: [],
        created_at: 1,
        updated_at: 1,
        kind,
        mode: kind === "sub" ? "subagent" : "primary",
        editable_fields: [],
        source: "user",
    };
}

beforeEach(() => {
    listAgentsMock.mockReset();
    localStorage.clear();
});

describe("useAgentSelection workspace reload", () => {
    it("loads the global catalog on mount and reloads for a workspace", async () => {
        listAgentsMock.mockResolvedValueOnce([agent("main")]);
        const { result } = renderHook(() => useAgentSelection());
        await waitFor(() => expect(result.current.agents).toHaveLength(1));
        expect(listAgentsMock).toHaveBeenCalledWith(null);

        listAgentsMock.mockResolvedValueOnce([agent("main"), agent("repo-bot")]);
        await act(async () => {
            result.current.reloadAgents("/repo");
        });
        await waitFor(() =>
            expect(result.current.agents.map((item) => item.key)).toContain(
                "repo-bot",
            ),
        );
        expect(listAgentsMock).toHaveBeenLastCalledWith("/repo");
    });

    it("discards a stale response from an earlier workspace", async () => {
        listAgentsMock.mockResolvedValueOnce([agent("main")]);
        const { result } = renderHook(() => useAgentSelection());
        await waitFor(() => expect(result.current.agents).toHaveLength(1));

        let resolveA!: (value: NovaAgent[]) => void;
        let resolveB!: (value: NovaAgent[]) => void;
        listAgentsMock
            .mockImplementationOnce(
                () =>
                    new Promise<NovaAgent[]>((resolve) => {
                        resolveA = resolve;
                    }),
            )
            .mockImplementationOnce(
                () =>
                    new Promise<NovaAgent[]>((resolve) => {
                        resolveB = resolve;
                    }),
            );

        act(() => {
            result.current.reloadAgents("/a");
            result.current.reloadAgents("/b");
        });
        await act(async () => {
            resolveB([agent("main"), agent("b-bot")]);
        });
        await waitFor(() =>
            expect(result.current.agents.map((item) => item.key)).toContain(
                "b-bot",
            ),
        );

        await act(async () => {
            resolveA([agent("main"), agent("a-bot")]);
        });
        expect(result.current.agents.map((item) => item.key)).not.toContain(
            "a-bot",
        );
    });
});
