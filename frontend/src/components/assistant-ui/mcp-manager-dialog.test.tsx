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
    getMcpTrustProject: vi.fn(),
    setMcpTrustProject: vi.fn(),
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
const addMcpServerMock = vi.mocked(novaApi.addMcpServer);
const updateMcpServerMock = vi.mocked(novaApi.updateMcpServer);
const deleteMcpServerMock = vi.mocked(novaApi.deleteMcpServer);
const getMcpTrustProjectMock = vi.mocked(novaApi.getMcpTrustProject);
const setMcpTrustProjectMock = vi.mocked(novaApi.setMcpTrustProject);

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
    if (!Element.prototype.scrollIntoView) {
        Element.prototype.scrollIntoView =
            (() => {}) as unknown as Element["scrollIntoView"];
    }
});

beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    listMcpServersMock.mockResolvedValue([server()]);
    getMcpAuthStatusMock.mockResolvedValue({ remote: status("none") });
    startMcpAuthMock.mockResolvedValue("https://issuer.example/authorize?x=1");
    clearMcpAuthMock.mockResolvedValue(undefined);
    addMcpServerMock.mockResolvedValue([]);
    updateMcpServerMock.mockResolvedValue([]);
    deleteMcpServerMock.mockResolvedValue([]);
    getMcpTrustProjectMock.mockResolvedValue(false);
    setMcpTrustProjectMock.mockImplementation(async (trusted) => trusted);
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

    it("badges the scope and marks an untrusted project server as not loaded", async () => {
        listMcpServersMock.mockResolvedValue([
            server({ name: "proj", scope: "project", active: false }),
            server({ name: "mine", scope: "local", active: true }),
        ]);
        render(<McpManagerContent />);

        expect(await screen.findByText("Not loaded (untrusted project)")).toBeTruthy();
        expect(screen.getByText("Project")).toBeTruthy();
        expect(screen.getByText("Local")).toBeTruthy();
    });

    it("toggles project trust through the endpoint and refreshes the list", async () => {
        getMcpTrustProjectMock
            .mockResolvedValueOnce(false)
            .mockResolvedValue(true);
        setMcpTrustProjectMock.mockResolvedValue(true);
        render(<McpManagerContent />);

        const toggle = await screen.findByRole("switch", {
            name: "Trust project servers",
        });
        expect(toggle.getAttribute("aria-checked")).toBe("false");
        fireEvent.click(toggle);

        await waitFor(() =>
            expect(setMcpTrustProjectMock).toHaveBeenCalledWith(true),
        );
        await waitFor(() =>
            expect(listMcpServersMock).toHaveBeenCalledTimes(2),
        );
        expect(toggle.getAttribute("aria-checked")).toBe("true");
    });

    it("writes the chosen scope on add", async () => {
        render(<McpManagerContent />);
        fireEvent.click(await screen.findByText("Add server"));

        fireEvent.change(screen.getByPlaceholderText("filesystem"), {
            target: { value: "newproj" },
        });
        fireEvent.change(screen.getByPlaceholderText("npx"), {
            target: { value: "npx" },
        });
        fireEvent.click(screen.getByRole("combobox", { name: "Scope" }));
        fireEvent.click(
            await screen.findByRole("option", { name: "Project" }),
        );
        expect(
            await screen.findByText(/secrets must be \{env:NAME\}/),
        ).toBeTruthy();

        const addButtons = screen.getAllByText("Add server");
        fireEvent.click(addButtons[addButtons.length - 1]);

        await waitFor(() =>
            expect(addMcpServerMock).toHaveBeenCalledWith(
                expect.objectContaining({ scope: "project", name: "newproj" }),
            ),
        );
    });

    it("keeps scope read-only while editing and saves within the original layer", async () => {
        listMcpServersMock.mockResolvedValue([
            server({ name: "proj", scope: "project", active: true }),
        ]);
        render(<McpManagerContent />);

        fireEvent.click(
            await screen.findByRole("button", { name: "Edit proj" }),
        );
        const scopeSelect = await screen.findByRole("combobox", {
            name: "Scope",
        });
        expect(scopeSelect.hasAttribute("disabled")).toBe(true);
        expect(
            screen.getByText(/cannot be changed while editing/),
        ).toBeTruthy();

        fireEvent.click(screen.getByText("Save"));

        await waitFor(() =>
            expect(updateMcpServerMock).toHaveBeenCalledWith(
                "proj",
                expect.objectContaining({ scope: "project" }),
            ),
        );
        expect(deleteMcpServerMock).not.toHaveBeenCalled();
    });
});
