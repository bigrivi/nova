/** MCP servers as the backend reports them: what loaded, what did not, and why. */
import { type JsonResponse, jsonInit, request, send } from "./client.ts";
import type { NovaMcpAuthStatus, NovaMcpServer } from "./types.ts";

/** Every configured server, with the tool list an agent actually got. */
export async function listMcpServers(): Promise<NovaMcpServer[]> {
    const payload = await request<JsonResponse<NovaMcpServer>>("/api/mcp-servers");
    return payload.items;
}

/**
 * Remove a server from the config and reload the rest.
 *
 * The response is the refreshed list, so the caller does not have to refetch to
 * see the server disappear.
 */
export async function deleteMcpServer(name: string): Promise<NovaMcpServer[]> {
    const payload = await request<JsonResponse<NovaMcpServer>>(
        "/api/config/mcp/delete",
        jsonInit("POST", { name }),
    );
    return payload.items;
}

/** Every configured server's stored-token state, keyed by server name. */
export async function getMcpAuthStatus(): Promise<
    Record<string, NovaMcpAuthStatus>
> {
    const payload = await request<{ servers: Record<string, NovaMcpAuthStatus> }>(
        "/api/config/mcp/auth/status",
    );
    return payload.servers;
}

/** Begin OAuth for one server; the caller opens the returned URL itself. */
export async function startMcpAuth(name: string): Promise<string> {
    const payload = await request<{
        authorization_url: string;
        expires_in: number;
    }>("/api/config/mcp/auth/start", jsonInit("POST", { name }));
    return payload.authorization_url;
}

/** Forget one server's stored token; the server reconnects without it. */
export async function clearMcpAuth(name: string): Promise<void> {
    await send("/api/config/mcp/auth/clear", jsonInit("POST", { name }));
}
