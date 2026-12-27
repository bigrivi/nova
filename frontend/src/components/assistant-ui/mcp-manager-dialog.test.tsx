// @vitest-environment jsdom
//
// McpManagerContent OAuth chrome: per-server auth badge and the Connect /
// Clear button for remote servers only. The API is mocked at the nova-api
// seam the dialog already crosses for its server list.

import {
    cleanup,
    fireEvent,
    render,
    screen,
    waitFor,
} from "@testing-library/react";
import {
    afterEach,
    beforeAll,
    beforeEach,
    describe,
    expect,
    it,
    vi,
} from "vitest";

import * as novaApi from "@/lib/nova-api";
import type { NovaMcpAuthStatus, NovaMcpServerRecord } from "@/types/nova";
import i18n from "../../i18n";
import { McpManagerContent } from "./mcp-manager-dialog";

vi.mock("@/lib/nova-api", () => ({
    listMcpServers: vi.fn(),
    getMcpAuthStatus: vi.fn(),
    startMcpAuth: vi.fn(),
    clearMcpAuth: vi.fn(),
    addMcpServer: vi.fn(),
    updateMcpServer: vi.fn(),
    deleteMcpServer: vi.fn(),
    testMcpServer: vi.fn(),
}));

vi.mock("react-i18next", async (importOriginal) => {
    const actual = await importOriginal<typeof import("react-i18next")>();
    return {
        ...actual,
        useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    };
});

const listMcpServersMock = vi.mocked(novaApi.listMcpServers);
const getMcpAuthStatusMock = vi.mocked(novaApi.getMcpAuthStatus);
const startMcpAuthMock = vi.mocked(novaApi.startMcpAuth);
const clearMcpAuthMock = vi.mocked(novaApi.clearMcpAuth);

function server(
    overrides: Partial<NovaMcpServerRecord> = {},
): NovaMcpServerRecord {
    return {
        name: "remote",
        transport: "http",
        command: "",
        args: [],
        url: "https://example.com/mcp",
        env_keys: [],
        header_keys: [],
        loaded_tools: [],
        skipped_tools: null,
        error: null,
        ...overrides,
    };
}

function status(state: NovaMcpAuthStatus["state"]): NovaMcpAuthStatus {
    return { state, expires_at: state === "none" ? null : 1_900_000_000_000 };
}

beforeAll(async () => {
    await i18n.changeLanguage("en");
});

beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    listMcpServersMock.mockResolvedValue([server()]);
    getMcpAuthStatusMock.mockResolvedValue({ remote: status("none") });
    startMcpAuthMock.mockResolvedValue("https://issuer.example/authorize?x=1");
    clearMcpAuthMock.mockResolvedValue(undefined);
    vi.spyOn(window, "open").mockReturnValue(null);
});

afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
});

describe("McpManagerContent OAuth", () => {
    it("renders the Connect button for an http server and opens the authorization URL", async () => {
        render(<McpManagerContent />);

        fireEvent.click(await screen.findByText("Connect"));

        await waitFor(() =>
            expect(startMcpAuthMock).toHaveBeenCalledWith("remote"),
        );
        expect(window.open).toHaveBeenCalledWith(
            "https://issuer.example/authorize?x=1",
            "_blank",
        );
        expect(
            await screen.findByText(
                "Complete the authorization in the opened tab, then refresh this list.",
            ),
        ).toBeTruthy();
    });

    it("shows Clear when a token is stored and refreshes after clearing", async () => {
        getMcpAuthStatusMock.mockResolvedValue({ remote: status("valid") });
        render(<McpManagerContent />);

        fireEvent.click(await screen.findByText("Clear"));

        await waitFor(() =>
            expect(clearMcpAuthMock).toHaveBeenCalledWith("remote"),
        );
        await waitFor(() =>
            expect(listMcpServersMock).toHaveBeenCalledTimes(2),
        );
        expect(screen.queryByText("Connect")).toBeNull();
    });

    it("shows no auth button or badge for a stdio server", async () => {
        listMcpServersMock.mockResolvedValue([
            server({
                name: "local",
                transport: "stdio",
                command: "npx",
                url: "",
            }),
        ]);
        getMcpAuthStatusMock.mockResolvedValue({ local: status("none") });
        render(<McpManagerContent />);

        await screen.findByText("local");
        expect(screen.queryByText("Connect")).toBeNull();
        expect(screen.queryByText("Not authorized")).toBeNull();
    });

    it("renders all three auth state badges", async () => {
        listMcpServersMock.mockResolvedValue([
            server({ name: "a-none" }),
            server({ name: "a-valid" }),
            server({ name: "a-expired" }),
        ]);
        getMcpAuthStatusMock.mockResolvedValue({
            "a-none": status("none"),
            "a-valid": status("valid"),
            "a-expired": status("expired"),
        });
        render(<McpManagerContent />);

        await screen.findByText("a-none");
        expect(screen.getByText("Not authorized")).toBeTruthy();
        expect(screen.getByText("Authorized")).toBeTruthy();
        expect(screen.getByText("Authorization expired")).toBeTruthy();
    });
});
