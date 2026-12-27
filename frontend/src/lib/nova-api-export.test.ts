// @vitest-environment jsdom
//
// downloadSessionExport: URL, filename from Content-Disposition (or the
// short-id fallback), and the blob/anchor dance a browser download needs.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { downloadSessionExport } from "./nova-api";

let fetchMock: ReturnType<typeof vi.fn>;
let clickSpy: ReturnType<typeof vi.spyOn>;
let objectUrlSpy: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    objectUrlSpy = vi
        .spyOn(URL, "createObjectURL")
        .mockReturnValue("blob:export");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    clickSpy = vi
        .spyOn(HTMLAnchorElement.prototype, "click")
        .mockImplementation(() => {});
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

function stubExport(headers: Record<string, string>) {
    fetchMock.mockResolvedValue(
        new Response("# chat", { status: 200, headers }),
    );
}

describe("downloadSessionExport", () => {
    it("downloads markdown under the server-provided filename", async () => {
        stubExport({
            "Content-Disposition": 'attachment; filename="my-chat.md"',
        });

        await expect(downloadSessionExport("ses_123456789")).resolves.toBe(
            "my-chat.md",
        );

        const [url] = fetchMock.mock.calls[0] as [string];
        expect(url).toBe("/api/sessions/ses_123456789/export?format=md");
        expect(objectUrlSpy).toHaveBeenCalledWith(
            expect.objectContaining({ size: "# chat".length }),
        );
        expect(clickSpy).toHaveBeenCalledTimes(1);
    });

    it("falls back to the short session id when no filename is offered", async () => {
        stubExport({});

        await expect(
            downloadSessionExport("ses_123456789", "jsonl"),
        ).resolves.toBe("ses_1234.jsonl");

        const [url] = fetchMock.mock.calls[0] as [string];
        expect(url).toBe("/api/sessions/ses_123456789/export?format=jsonl");
    });

    it("surfaces a backend error instead of downloading", async () => {
        fetchMock.mockResolvedValue(
            new Response(JSON.stringify({ detail: "Session 'x' not found" }), {
                status: 404,
                headers: { "Content-Type": "application/json" },
            }),
        );

        await expect(downloadSessionExport("x")).rejects.toThrow(
            "Session 'x' not found",
        );
        expect(clickSpy).not.toHaveBeenCalled();
    });
});
