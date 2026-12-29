import { afterEach, describe, expect, test } from "bun:test";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createElement } from "react";

import { AppProvider } from "../context/app.tsx";
import { useChatStore } from "../stores/chat-store.ts";
import { useStatuslineStore } from "../stores/statusline-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { defaultStatuslineConfig } from "../lib/statusline-config.ts";

const { testRender } = await import("@opentui/react/test-utils");
const { StatusBar } = await import("./StatusBar.tsx");

const savedEnv = {
    novaHome: process.env.NOVA_HOME,
    novaVersion: process.env.NOVA_VERSION,
};
let dir = "";

async function settle(setup: { flush: () => Promise<void> }): Promise<void> {
    for (let pass = 0; pass < 6; pass += 1) {
        await setup.flush();
        await new Promise((resolve) => setTimeout(resolve, 20));
    }
}

function useConfig(config: unknown): void {
    dir = mkdtempSync(join(tmpdir(), "nova-statusbar-"));
    process.env.NOVA_HOME = dir;
    writeFileSync(join(dir, "tui.json"), JSON.stringify(config));
}

async function renderStatusBar() {
    const setup = await testRender(
        createElement(
            AppProvider,
            null,
            createElement(StatusBar),
        ),
        { width: 120, height: 6 },
    );
    await settle(setup);
    return setup;
}

afterEach(() => {
    useTabStore.getState().reset();
    useChatStore.getState().reset();
    useStatuslineStore.setState({
        ...defaultStatuslineConfig(),
        hydrated: false,
    });
    if (savedEnv.novaHome === undefined) {
        delete process.env.NOVA_HOME;
    } else {
        process.env.NOVA_HOME = savedEnv.novaHome;
    }
    if (savedEnv.novaVersion === undefined) {
        delete process.env.NOVA_VERSION;
    } else {
        process.env.NOVA_VERSION = savedEnv.novaVersion;
    }
    if (dir) {
        rmSync(dir, { recursive: true, force: true });
        dir = "";
    }
});

describe("StatusBar", () => {
    test("enabled=false renders nothing", async () => {
        useConfig({ statusline: { enabled: false, items: ["model"] } });
        const setup = await renderStatusBar();
        try {
            expect(setup.captureCharFrame()).not.toContain("no model");
        } finally {
            setup.renderer.destroy();
        }
    });

    test("renders only the configured items in order, with the session label", async () => {
        useConfig({
            statusline: { enabled: true, items: ["model", "session", "version"] },
        });
        process.env.NOVA_VERSION = "9.9.9";
        const tab = useTabStore.getState().create({
            sessionId: "abcdef1234567890",
            title: "My Chat",
        });
        useTabStore.getState().select(tab.id);
        useChatStore.setState({ sessionId: "abcdef1234567890" });

        const setup = await renderStatusBar();
        try {
            const frame = setup.captureCharFrame();
            expect(frame).toContain("My Chat");
            expect(frame).toContain("v9.9.9");
            expect(frame).toContain("no model");
            // Unconfigured groups stay out entirely.
            expect(frame).not.toContain("ctx");
            expect(frame).not.toContain("main");
            expect(frame.indexOf("no model")).toBeGreaterThan(0);
            expect(frame.indexOf("no model")).toBeLessThan(
                frame.indexOf("My Chat"),
            );
            expect(frame.indexOf("My Chat")).toBeLessThan(
                frame.indexOf("v9.9.9"),
            );
        } finally {
            setup.renderer.destroy();
        }
    });

    test("session falls back to the short session id for a draft tab", async () => {
        useConfig({ statusline: { enabled: true, items: ["session"] } });
        const tab = useTabStore.getState().create({
            sessionId: "abcdef1234567890",
        });
        useTabStore.getState().select(tab.id);
        useChatStore.setState({ sessionId: "abcdef1234567890" });

        const setup = await renderStatusBar();
        try {
            const frame = setup.captureCharFrame();
            expect(frame).toContain("abcdef12");
            expect(frame).not.toContain("abcdef1234567890");
        } finally {
            setup.renderer.destroy();
        }
    });
});
