// @vitest-environment jsdom
//
// Bootstrap: agent preselect is fetched in parallel with the first-paint batch,
// and its failure stays best-effort.

import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as novaApi from "../../lib/nova-api";
import type { NovaModelRecord } from "../../types/nova";
import { useBootstrap, type BootstrapSetters } from "./useBootstrap";

vi.mock("../../lib/nova-api", () => ({
    getAgent: vi.fn(),
    listModels: vi.fn(),
    listProjects: vi.fn(),
    listProviders: vi.fn(),
    listSessions: vi.fn(),
}));

vi.mock("../../lib/auth", () => ({
    subscribeToUnauthorized: vi.fn(() => () => {}),
}));

const MODEL: NovaModelRecord = {
    id: "deepseek:chat",
    provider: "deepseek",
    provider_name: "DeepSeek",
    model: "chat",
    label: "Chat",
    tools: true,
    efforts: [],
};

function makeSetters() {
    return {
        setModels: vi.fn(),
        setProviders: vi.fn(),
        setThreads: vi.fn(),
        setProjects: vi.fn(),
        setSelectedModelId: vi.fn(),
        setReasoningEffort: vi.fn(),
    } satisfies BootstrapSetters;
}

const listModelsMock = vi.mocked(novaApi.listModels);
const listProvidersMock = vi.mocked(novaApi.listProviders);
const listSessionsMock = vi.mocked(novaApi.listSessions);
const listProjectsMock = vi.mocked(novaApi.listProjects);
const getAgentMock = vi.mocked(novaApi.getAgent);

beforeEach(() => {
    vi.clearAllMocks();
    listProvidersMock.mockResolvedValue([]);
    listSessionsMock.mockResolvedValue([]);
    listProjectsMock.mockResolvedValue([]);
});

describe("useBootstrap", () => {
    it("asks for the main agent while the other boot requests are pending", async () => {
        let resolveModels: (models: NovaModelRecord[]) => void = () => {};
        listModelsMock.mockImplementation(
            () =>
                new Promise<NovaModelRecord[]>((resolve) => {
                    resolveModels = resolve;
                }),
        );
        getAgentMock.mockResolvedValue(null);

        const setters = makeSetters();
        renderHook(() => useBootstrap(setters));

        await waitFor(() =>
            expect(getAgentMock).toHaveBeenCalledWith("main"),
        );
        expect(listModelsMock).toHaveBeenCalled();

        resolveModels([]);
        await waitFor(() => expect(setters.setModels).toHaveBeenCalled());
    });

    it("preselects the agent's model and reasoning effort", async () => {
        listModelsMock.mockResolvedValue([MODEL]);
        getAgentMock.mockResolvedValue({
            provider: "deepseek",
            model: "chat",
            reasoning_effort: "high",
        });

        const setters = makeSetters();
        renderHook(() => useBootstrap(setters));

        await waitFor(() =>
            expect(setters.setSelectedModelId).toHaveBeenCalledWith(
                "deepseek:chat",
            ),
        );
        expect(setters.setReasoningEffort).toHaveBeenCalledWith("high");
        expect(setters.setModels).toHaveBeenCalledWith([MODEL]);
    });

    it("still applies bootstrap state when the agent lookup fails", async () => {
        listModelsMock.mockResolvedValue([MODEL]);
        getAgentMock.mockRejectedValue(new Error("no agent endpoint"));

        const setters = makeSetters();
        renderHook(() => useBootstrap(setters));

        await waitFor(() => expect(setters.setModels).toHaveBeenCalledWith([MODEL]));
        expect(setters.setSelectedModelId).not.toHaveBeenCalled();
    });
});
