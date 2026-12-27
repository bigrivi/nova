// @vitest-environment jsdom

import { act, cleanup, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fetchSlashCommands } from "../../lib/nova-api";
import { useComposerStore } from "../../stores/composer-store";
import type { NovaSlashCommands } from "../../types/nova";
import { useNovaRuntime } from "./useNovaRuntime";

vi.mock("@assistant-ui/react", () => ({
    AuiConfig: () => ({}),
    CompositeAttachmentAdapter: class {
        send = vi.fn();
    },
    SimpleImageAttachmentAdapter: class {},
    SimpleTextAttachmentAdapter: class {},
    Tools: () => ({}),
    useExternalStoreRuntime: () => ({
        thread: {
            composer: {
                getState: () => ({ attachments: [] }),
                clearAttachments: () => {},
            },
        },
    }),
}));

vi.mock("../../components/assistant-ui/toolkit", () => ({ toolkit: {} }));

vi.mock("../../lib/nova-api", () => ({
    fetchSlashCommands: vi.fn(),
}));

const catalog: NovaSlashCommands = {
    commands: [
        {
            name: "review",
            description: "Review code",
            body: "Review $1",
            scope: "project",
        },
    ],
    skills: [
        {
            id: "review",
            name: "Reviewer",
            description: "Skill review",
            body: "Skill $1",
            scope: "user",
        },
    ],
};

function makeDeps() {
    return {
        setThreadMessages: vi.fn(),
        submitPrompt: vi.fn(async () => {}),
        regenerate: vi.fn(async () => {}),
        handleCancel: vi.fn(async () => {}),
        switchToDraftThread: vi.fn(),
        selectThread: vi.fn(),
        handleRenameThread: vi.fn(async () => {}),
        handleDeleteThread: vi.fn(async () => {}),
        slashWorkspaceDir: "/ws",
    };
}

beforeEach(() => {
    cleanup();
    vi.mocked(fetchSlashCommands).mockReset();
    vi.mocked(fetchSlashCommands).mockResolvedValue(catalog);
    useComposerStore.getState().clear();
});

describe("useNovaRuntime slash expansion on submit", () => {
    it("expands a known custom command and keeps the raw slash text as title source", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/review foo");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "Review foo",
            undefined,
            "/review foo",
        );
    });

    it("sends an unknown slash word unchanged", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/nope x");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "/nope x",
            undefined,
            undefined,
        );
    });

    it("expands a shadowed skill via the skill: prefix", async () => {
        const deps = makeDeps();
        useComposerStore.getState().setText("/skill:review foo");
        const { result } = renderHook(() => useNovaRuntime(deps));

        await act(async () => {
            await result.current.handleComposerSubmit();
        });

        expect(deps.submitPrompt).toHaveBeenCalledWith(
            "Skill foo",
            undefined,
            "/skill:review foo",
        );
    });
});
