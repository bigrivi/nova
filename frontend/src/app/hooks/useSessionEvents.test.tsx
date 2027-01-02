// @vitest-environment jsdom

import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { StreamController } from "../../lib/stream-controller";
import { usePluginFrameStore } from "../../stores/plugin-frame-store";
import { useSessionEvents } from "./useSessionEvents";

class FakeEventSource {
    static instances: FakeEventSource[] = [];

    onmessage: ((event: MessageEvent) => void) | null = null;
    closed = false;
    url: string;

    constructor(url: string) {
        this.url = url;
        FakeEventSource.instances.push(this);
    }

    close(): void {
        this.closed = true;
    }
}

let visibilityState = "visible";

function makeController(): StreamController {
    return {
        submit: vi.fn(async () => {}),
        regenerate: vi.fn(async () => {}),
        resume: vi.fn(async () => {}),
        cancel: vi.fn(async () => {}),
        abort: vi.fn(),
        hasLocalStream: vi.fn(() => false),
        consumeOwnActive: vi.fn(() => false),
        parkTail: vi.fn(),
    };
}

function renderEvents() {
    const controller = makeController();
    const currentThreadIdRef = { current: "" };
    const rendered = renderHook(() =>
        useSessionEvents({ controller, currentThreadIdRef }),
    );
    return { controller, ...rendered };
}

beforeEach(() => {
    cleanup();
    usePluginFrameStore.getState().clear();
    FakeEventSource.instances = [];
    visibilityState = "visible";
    vi.stubGlobal("EventSource", FakeEventSource);
    Object.defineProperty(document, "visibilityState", {
        configurable: true,
        get: () => visibilityState,
    });
});

afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
});

describe("useSessionEvents reconnect on visibility return", () => {
    it("reopens after pagehide + visible, sharing the message handler", () => {
        renderEvents();
        const first = FakeEventSource.instances[0];
        expect(first).toBeDefined();

        act(() => {
            window.dispatchEvent(new Event("pagehide"));
        });
        expect(first.closed).toBe(true);

        visibilityState = "visible";
        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });

        expect(FakeEventSource.instances).toHaveLength(2);
        const second = FakeEventSource.instances[1];
        expect(second.closed).toBe(false);
        expect(second.onmessage).toBe(first.onmessage);

        // Single-flight: another visible event while open opens nothing.
        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });
        expect(FakeEventSource.instances).toHaveLength(2);
    });

    it("does not reconnect on visible when pagehide never closed it", () => {
        renderEvents();

        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });

        expect(FakeEventSource.instances).toHaveLength(1);
        expect(FakeEventSource.instances[0].closed).toBe(false);
    });

    it("seeds plugin data from the snapshot and applies live plugin frames", () => {
        renderEvents();
        const source = FakeEventSource.instances[0];
        expect(source).toBeDefined();
        const send = (payload: unknown) =>
            act(() => {
                source.onmessage?.({
                    data: JSON.stringify(payload),
                } as MessageEvent);
            });

        send({
            type: "snapshot",
            active: [],
            tasks: [],
            plugins: [
                {
                    type: "plugin",
                    plugin_id: "board",
                    kind: "tasks",
                    session_id: "s-1",
                    data: { from: "snapshot" },
                },
            ],
        });
        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { from: "snapshot" },
        });

        send({
            type: "plugin",
            plugin_id: "board",
            kind: "tasks",
            session_id: "s-1",
            data: { from: "live" },
        });
        expect(usePluginFrameStore.getState().dataByKey).toEqual({
            "board::tasks::s-1": { from: "live" },
        });

        // An old-server snapshot without plugins reseeds to empty.
        send({ type: "snapshot", active: [], tasks: [] });
        expect(usePluginFrameStore.getState().dataByKey).toEqual({});
    });

    it("unmount closes whichever source is current", () => {
        const { unmount } = renderEvents();
        act(() => {
            window.dispatchEvent(new Event("pagehide"));
        });
        act(() => {
            document.dispatchEvent(new Event("visibilitychange"));
        });
        const second = FakeEventSource.instances[1];

        unmount();

        expect(second.closed).toBe(true);
    });
});
