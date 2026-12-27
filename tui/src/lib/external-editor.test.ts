import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { writeFileSync } from "node:fs";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { editTextInExternalEditor, pickEditor } from "./external-editor.ts";

describe("pickEditor", () => {
    test("prefers VISUAL over EDITOR over vi", () => {
        expect(pickEditor({ VISUAL: "code -w", EDITOR: "vim" })).toBe("code -w");
        expect(pickEditor({ EDITOR: "vim" })).toBe("vim");
        expect(pickEditor({})).toBe("vi");
        expect(pickEditor({ VISUAL: "  ", EDITOR: "nano" })).toBe("nano");
    });
});

describe("editTextInExternalEditor", () => {
    test("round-trips text through the temp file and suspends/resumes around it", async () => {
        const dir = mkdtempSync(join(tmpdir(), "nova-editor-"));
        const order: string[] = [];
        let seenPath = "";
        const edited = await editTextInExternalEditor("draft", {
            tmpDir: dir,
            env: { EDITOR: "fake-editor" },
            suspend: async () => {
                order.push("suspend");
            },
            resume: async () => {
                order.push("resume");
            },
            spawnEditor: (editor, filePath) => {
                order.push(`spawn:${editor}`);
                seenPath = filePath;
                expect(readFileSync(filePath, "utf8")).toBe("draft");
                writeFileSync(filePath, "edited draft", "utf8");
                return 0;
            },
        });
        expect(edited).toBe("edited draft");
        expect(order).toEqual(["suspend", "spawn:fake-editor", "resume"]);
        expect(existsSync(seenPath)).toBe(false);
    });

    test("returns null on a non-zero editor exit and still cleans up", async () => {
        const dir = mkdtempSync(join(tmpdir(), "nova-editor-"));
        let seenPath = "";
        let resumed = false;
        const edited = await editTextInExternalEditor("keep me", {
            tmpDir: dir,
            spawnEditor: (_editor, filePath) => {
                seenPath = filePath;
                writeFileSync(filePath, "discarded", "utf8");
                return 1;
            },
            resume: async () => {
                resumed = true;
            },
        });
        expect(edited).toBeNull();
        expect(resumed).toBe(true);
        expect(existsSync(seenPath)).toBe(false);
    });
});
