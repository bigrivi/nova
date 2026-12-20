import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
    clearAllDrafts,
    clearDraft,
    draftsPath,
    flushComposerDrafts,
    hasDraft,
    hydrateComposerDrafts,
    readDraft,
    writeDraft,
} from "./composer-drafts.ts";
import { useTabStore } from "../stores/tab-store.ts";

const originalHome = process.env.NOVA_HOME;

function tempHome(): string {
    process.env.NOVA_HOME = mkdtempSync(join(tmpdir(), "nova-drafts-"));
    return process.env.NOVA_HOME;
}

beforeEach(() => {
    clearAllDrafts();
    useTabStore.getState().reset();
});

afterEach(() => {
    clearAllDrafts();
    useTabStore.getState().reset();
    if (originalHome === undefined) delete process.env.NOVA_HOME;
    else process.env.NOVA_HOME = originalHome;
});

describe("composer draft persistence", () => {
    test("session and startup drafts reload after a restart", () => {
        tempHome();
        const cwd = "/workspace/one";
        hydrateComposerDrafts(cwd);
        const session = useTabStore.getState().create({ sessionId: "s1" });
        const draft = useTabStore.getState().create();
        writeDraft(session.id, {
            text: "hello draft",
            files: [{ path: "/tmp/a.txt", name: "a.txt", kind: "file" }],
        });
        writeDraft(draft.id, { text: "new chat draft", files: [] });
        flushComposerDrafts();

        // Simulate a restart: new random tab ids, same sessions.
        clearAllDrafts();
        useTabStore.getState().reset();
        hydrateComposerDrafts(cwd);
        const restoredSession = useTabStore
            .getState()
            .create({ sessionId: "s1" });
        const restoredDraft = useTabStore.getState().create();

        expect(readDraft(restoredSession.id)).toEqual({
            text: "hello draft",
            files: [{ path: "/tmp/a.txt", name: "a.txt", kind: "file" }],
        });
        expect(hasDraft(restoredSession.id)).toBe(true);
        expect(readDraft(restoredDraft.id)?.text).toBe("new chat draft");
    });

    test("clearing a draft removes it from disk", () => {
        tempHome();
        const cwd = "/workspace/clear";
        hydrateComposerDrafts(cwd);
        const tab = useTabStore.getState().create({ sessionId: "s2" });
        writeDraft(tab.id, { text: "temporary", files: [] });
        flushComposerDrafts();

        clearDraft(tab.id);
        flushComposerDrafts();

        clearAllDrafts();
        hydrateComposerDrafts(cwd);
        const restored = useTabStore.getState().create({ sessionId: "s2" });
        expect(readDraft(restored.id)).toBeUndefined();
        expect(hasDraft(restored.id)).toBe(false);
    });

    test("image payloads stay in memory and are not written to disk", () => {
        tempHome();
        const cwd = "/workspace/images";
        hydrateComposerDrafts(cwd);
        const tab = useTabStore.getState().create({ sessionId: "s3" });
        writeDraft(tab.id, {
            text: "look",
            files: [
                {
                    path: "/tmp/shot.png",
                    name: "shot.png",
                    kind: "image",
                    image: {
                        path: "/tmp/shot.png",
                        name: "shot.png",
                        mime: "image/png",
                        dataUrl: "data:image/png;base64,SECRET",
                    },
                },
            ],
        });
        flushComposerDrafts();

        const raw = readFileSync(draftsPath(), "utf-8");
        expect(raw).not.toContain("data:image");
        expect(raw).not.toContain("SECRET");

        clearAllDrafts();
        hydrateComposerDrafts(cwd);
        const restored = useTabStore.getState().create({ sessionId: "s3" });
        expect(readDraft(restored.id)?.files).toEqual([
            { path: "/tmp/shot.png", name: "shot.png", kind: "image" },
        ]);
    });

    test("workspaces keep separate drafts", () => {
        tempHome();
        hydrateComposerDrafts("/workspace/a");
        const a = useTabStore.getState().create({ sessionId: "shared" });
        writeDraft(a.id, { text: "draft a", files: [] });
        flushComposerDrafts();

        hydrateComposerDrafts("/workspace/b");
        const b = useTabStore.getState().create({ sessionId: "shared" });
        expect(readDraft(b.id)).toBeUndefined();
        writeDraft(b.id, { text: "draft b", files: [] });
        flushComposerDrafts();

        clearAllDrafts();
        hydrateComposerDrafts("/workspace/a");
        expect(
            readDraft(useTabStore.getState().create({ sessionId: "shared" }).id)
                ?.text,
        ).toBe("draft a");
    });
});
