import type {
    NovaSessionRoute,
    NovaAgent,
    NovaAgentCreateRequest,
    NovaAttachmentData,
    NovaCheckpoint,
    NovaCheckpointRestoreReport,
    NovaDirectoryListing,
    NovaMcpAuthStatus,
    NovaMcpServerInput,
    NovaMcpServerRecord,
    NovaMcpTestResult,
    NovaMemoryRecord,
    NovaMessageCursor,
    NovaMessageRecord,
    NovaModelCreateRequest,
    NovaModelRecord,
    NovaGitDiff,
    NovaGitStatus,
    NovaGoal,
    NovaGoalAction,
    NovaLoop,
    NovaLoopAction,
    NovaLoopSetPayload,
    NovaModelUpdateRequest,
    NovaPlan,
    NovaPluginContribution,
    NovaProject,
    NovaProviderCreateRequest,
    NovaProviderPreset,
    NovaProviderRecord,
    NovaProviderUpdateRequest,
    NovaPrCommentsResult,
    NovaScheduleCreateRequest,
    NovaScheduleJob,
    NovaScheduleUpdateRequest,
    NovaSessionSummary,
    NovaSlashCommands,
    NovaStreamEvent,
} from "../types/nova";
import {
    normalizeMode,
    type PermissionMode,
} from "../stores/permission-store";
import { getAuthHeader, notifyUnauthorized } from "./auth";
import { extractSessionId, parseSseFrame } from "./thread-stream";

type JsonResponse<T> = {
    items: T[];
};

type StreamChatOptions = {
    message: string;
    /** Reasoning level for this turn; validated server-side. */
    reasoningEffort?: string | null;
    /** Permission mode for this turn; one of the three valid literals. */
    permissionMode?: PermissionMode | null;
    sessionId?: string | null;
    provider?: string | null;
    model?: string | null;
    agentKey?: string | null;
    workspaceDir?: string | null;
    projectId?: string | null;
    attachments?: NovaAttachmentData[];
    /** Re-run the last answer instead of appending a user turn. */
    regenerate?: boolean;
    onEvent: (event: NovaStreamEvent) => void;
    signal?: AbortSignal;
    resumeFromSequence?: number | null;
    onSequence?: (sequence: number) => void;
};

export type StreamStatus = {
    status: string;
    last_seq: number;
};

const LAST_SEQUENCE_KEY_PREFIX = "nova:lastSeq:";

function lastSequenceKey(sessionId: string): string {
    return `${LAST_SEQUENCE_KEY_PREFIX}${sessionId}`;
}

function readLocalStorage(key: string): string | null {
    try {
        if (typeof localStorage === "undefined") {
            return null;
        }
        return localStorage.getItem(key);
    } catch {
        return null;
    }
}

export function getLastSequence(sessionId: string): number | null {
    const raw = readLocalStorage(lastSequenceKey(sessionId));
    if (raw == null) {
        return null;
    }
    const parsed = Number.parseInt(raw, 10);
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function setLastSequence(sessionId: string, sequence: number): void {
    try {
        if (typeof localStorage === "undefined") {
            return;
        }
        localStorage.setItem(lastSequenceKey(sessionId), String(sequence));
    } catch {
        // Storage may be unavailable (private mode, quota); streaming still works.
    }
}

export function clearLastSequence(sessionId: string): void {
    try {
        if (typeof localStorage === "undefined") {
            return;
        }
        localStorage.removeItem(lastSequenceKey(sessionId));
    } catch {
        // ignore
    }
}

export async function getStreamStatus(
    sessionId: string,
): Promise<StreamStatus> {
    const response = await apiFetch(
        `/api/chat/stream/status?session_id=${encodeURIComponent(sessionId)}`,
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as StreamStatus;
}

export type ActiveStream = {
    session_id: string;
    status: string;
};

export async function getActiveStreams(): Promise<ActiveStream[]> {
    const response = await apiFetch(`/api/chat/stream/active`);
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    const body = (await response.json()) as { streams?: ActiveStream[] };
    return Array.isArray(body.streams) ? body.streams : [];
}

export async function cancelBackgroundTask(
    taskId: string,
    sessionId: string,
): Promise<void> {
    await parseJson<{ task_id: string; status: string }>(
        await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/cancel`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: sessionId }),
        }),
    );
}

const STREAM_MAX_ATTEMPTS = 6;
const STREAM_BACKOFF_BASE_MS = 1000;
const STREAM_BACKOFF_MAX_MS = 30000;

export function streamBackoffBaseMs(attempt: number): number {
    return Math.min(
        STREAM_BACKOFF_MAX_MS,
        STREAM_BACKOFF_BASE_MS * 2 ** Math.max(0, attempt),
    );
}

function streamBackoffDelayMs(attempt: number): number {
    return streamBackoffBaseMs(attempt) * (0.8 + Math.random() * 0.4);
}

function sleepMs(ms: number, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve, reject) => {
        if (signal?.aborted) {
            reject(new DOMException("Aborted", "AbortError"));
            return;
        }
        const timer = setTimeout(() => {
            signal?.removeEventListener("abort", onAbort);
            resolve();
        }, ms);
        const onAbort = () => {
            clearTimeout(timer);
            reject(new DOMException("Aborted", "AbortError"));
        };
        signal?.addEventListener("abort", onAbort, { once: true });
    });
}

function isAbortError(error: unknown): boolean {
    return (
        error instanceof DOMException ||
        (error instanceof Error && error.name === "AbortError")
    );
}

const API_BASE = (import.meta.env.VITE_NOVA_API_BASE_URL || "").replace(
    /\/$/,
    "",
);

function buildUrl(path: string) {
    return `${API_BASE}${path}`;
}

export function sessionEventsUrl(): string {
    return buildUrl("/api/events");
}

export type HealthStatus = {
    status: string;
    service: string;
    mode: string;
    version?: string | null;
};

/**
 * The permission mode configured on the server (`GET /api/permissions`).
 *
 * Never throws: an unreachable server or an unrecognized mode normalizes to
 * "ask", the safest default and the store's initial value.
 */
export async function getPermissions(): Promise<PermissionMode> {
    try {
        const payload = await parseJson<{ mode?: string | null }>(
            await apiFetch("/api/permissions"),
        );
        return normalizeMode(payload.mode ?? null);
    } catch {
        return "ask";
    }
}

/** Backend version for the sidebar badge; null when unreachable. */
export async function fetchAppVersion(): Promise<string | null> {
    try {
        const payload = await parseJson<HealthStatus>(
            await apiFetch("/health"),
        );
        return payload.version ?? null;
    } catch {
        return null;
    }
}

export async function apiFetch(
    path: string,
    init?: RequestInit,
): Promise<Response> {
    const authHeader = getAuthHeader();
    let headers: HeadersInit | undefined = init?.headers;
    if (Object.keys(authHeader).length > 0) {
        if (!headers) {
            headers = { ...authHeader };
        } else if (headers instanceof Headers) {
            headers.set("Authorization", authHeader["Authorization"] ?? "");
        } else if (Array.isArray(headers)) {
            headers = [...headers, ...Object.entries(authHeader)];
        } else {
            headers = { ...headers, ...authHeader };
        }
    }
    const response = await fetch(buildUrl(path), { ...init, headers });
    if (response.status === 401) {
        notifyUnauthorized();
    }
    return response;
}

async function parseErrorMessage(response: Response): Promise<string> {
    const raw = await response.text();
    if (!raw) {
        return `Request failed with status ${response.status}`;
    }

    try {
        const payload = JSON.parse(raw) as {
            detail?: string;
            message?: string;
        };
        return payload.detail || payload.message || raw;
    } catch {
        return raw;
    }
}

async function parseJson<T>(response: Response): Promise<T> {
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as T;
}

export async function listModels(): Promise<NovaModelRecord[]> {
    const payload = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/models"),
    );
    return payload.items;
}

export async function probeAuth(): Promise<void> {
    await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/models"),
    );
}

export async function listProviders(): Promise<NovaProviderRecord[]> {
    const payload = await parseJson<JsonResponse<NovaProviderRecord>>(
        await apiFetch("/api/providers"),
    );
    return payload.items;
}

export async function listAvailableModels(
    providerKey: string,
): Promise<string[]> {
    const payload = await parseJson<{
        provider: string;
        items: string[];
    }>(
        await apiFetch(
            `/api/providers/${encodeURIComponent(providerKey)}/available-models`,
        ),
    );
    return payload.items;
}

export async function listProviderPresets(): Promise<NovaProviderPreset[]> {
    const payload = await parseJson<JsonResponse<NovaProviderPreset>>(
        await apiFetch("/api/providers/presets"),
    );
    return payload.items;
}

export async function createProvider(
    payload: NovaProviderCreateRequest,
): Promise<{ models: NovaModelRecord[]; warning: string | null }> {
    // The provider is saved with every model it advertises. `warning` is set
    // when that catalogue could not be read — the provider still exists.
    const response = await parseJson<
        JsonResponse<NovaModelRecord> & { warning?: string | null }
    >(
        await apiFetch("/api/config/providers", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(payload),
        }),
    );
    return { models: response.items, warning: response.warning ?? null };
}

export async function createModel(
    payload: NovaModelCreateRequest,
): Promise<NovaModelRecord[]> {
    const response = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/config/models", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(payload),
        }),
    );
    return response.items;
}

export async function updateProvider(
    key: string,
    payload: NovaProviderUpdateRequest,
): Promise<NovaModelRecord[]> {
    const response = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/config/providers/update", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({ key, ...payload }),
        }),
    );
    return response.items;
}

export async function deleteProvider(key: string): Promise<NovaModelRecord[]> {
    const response = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/config/providers/delete", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({ key }),
        }),
    );
    return response.items;
}

export async function updateModel(
    provider: string,
    model: string,
    payload: NovaModelUpdateRequest,
): Promise<NovaModelRecord[]> {
    const response = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/config/models/update", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({ provider, model, ...payload }),
        }),
    );
    return response.items;
}

export async function deleteModel(
    provider: string,
    model: string,
): Promise<NovaModelRecord[]> {
    const response = await parseJson<JsonResponse<NovaModelRecord>>(
        await apiFetch("/api/config/models/delete", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({ provider, model }),
        }),
    );
    return response.items;
}

// ── MCP servers ──────────────────────────────────────────────────────

/** POST a JSON body and decode the reply, as every mutation below does. */
async function postJson<T>(path: string, body: unknown): Promise<T> {
    return parseJson<T>(
        await apiFetch(path, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify(body),
        }),
    );
}

export async function listMcpServers(): Promise<NovaMcpServerRecord[]> {
    const payload = await parseJson<JsonResponse<NovaMcpServerRecord>>(
        await apiFetch("/api/mcp-servers"),
    );
    return payload.items;
}

export async function addMcpServer(
    payload: NovaMcpServerInput,
): Promise<NovaMcpServerRecord[]> {
    return (
        await postJson<JsonResponse<NovaMcpServerRecord>>(
            "/api/config/mcp/add",
            payload,
        )
    ).items;
}

/**
 * Replace a server's stored config, optionally renaming it.
 *
 * `originalName` is how the server is stored; `payload.name` is what it becomes.
 * The config is replaced wholesale rather than merged, so a field the form
 * cleared is genuinely cleared instead of lingering from the old entry.
 */
export async function updateMcpServer(
    originalName: string,
    payload: NovaMcpServerInput,
): Promise<NovaMcpServerRecord[]> {
    return (
        await postJson<JsonResponse<NovaMcpServerRecord>>(
            "/api/config/mcp/update",
            { original_name: originalName, ...payload },
        )
    ).items;
}

export async function deleteMcpServer(
    name: string,
    scope: NovaMcpServerInput["scope"] = "user",
): Promise<NovaMcpServerRecord[]> {
    return (
        await postJson<JsonResponse<NovaMcpServerRecord>>(
            "/api/config/mcp/delete",
            { name, scope },
        )
    ).items;
}

/** Whether this repository's project MCP servers may load. */
export async function getMcpTrustProject(): Promise<boolean> {
    const payload = await parseJson<{ trusted: boolean }>(
        await apiFetch("/api/config/mcp/trust-project"),
    );
    return payload.trusted;
}

/** Persist the trust flag; the caller refreshes the list afterwards. */
export async function setMcpTrustProject(trusted: boolean): Promise<boolean> {
    const payload = await postJson<{ trusted: boolean }>(
        "/api/config/mcp/trust-project",
        { trusted },
    );
    return payload.trusted;
}

/**
 * Connect the given config now and report what the server offered.
 *
 * Resolves with the result either way -- an unreachable server is an answer, not
 * an exception -- so the caller renders the failure instead of catching it. Only
 * a malformed request reaches here as a throw.
 */
/** Every configured server's stored-token state, keyed by server name. */
export async function getMcpAuthStatus(): Promise<
    Record<string, NovaMcpAuthStatus>
> {
    const payload = await parseJson<{
        servers: Record<string, NovaMcpAuthStatus>;
    }>(await apiFetch("/api/config/mcp/auth/status"));
    return payload.servers;
}

/** Begin OAuth for one server; the caller opens the returned URL itself. */
export async function startMcpAuth(name: string): Promise<string> {
    const payload = await postJson<{
        authorization_url: string;
        expires_in: number;
    }>("/api/config/mcp/auth/start", { name });
    return payload.authorization_url;
}

/** Forget one server's stored token; the server reconnects without it. */
export async function clearMcpAuth(name: string): Promise<void> {
    await postJson("/api/config/mcp/auth/clear", { name });
}

export async function testMcpServer(
    payload: NovaMcpServerInput,
): Promise<NovaMcpTestResult> {
    return postJson<NovaMcpTestResult>("/api/config/mcp/test", payload);
}

/** Read the model a session runs with, so reopening it restores that model. */
export async function getSessionRoute(
    sessionId: string,
): Promise<NovaSessionRoute | null> {
    try {
        const response = await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/route`,
        );
        if (!response.ok) {
            return null;
        }
        return (await response.json()) as NovaSessionRoute;
    } catch {
        // Sessions recorded before routes existed answer 404; the caller then
        // keeps whatever the agent points at, which is what it always did.
        return null;
    }
}

export type SessionContextUsage = {
    used: number;
    limit: number;
    percent: number;
    message_count: number;
    // Summed from the usage the provider reported for each turn, so this is
    // what was billed rather than the estimate behind `used`. Null when no turn
    // reported any.
    prompt_tokens: number;
    cached_tokens: number;
    hit_rate: number | null;
    provider?: string;
    model?: string;
    window_limit?: number;
    distance_to_compaction_tokens?: number;
    breakdown?: {
        messages_tokens: number;
        prompt_overhead_tokens: number;
        by_role: Record<string, { count: number; tokens: number }>;
        image_messages: number;
    };
};

/**
 * Read a session's context-window usage, computed on demand from its stored
 * messages. Null when unreachable; the caller keeps whatever it showed.
 */
export async function fetchSessionContext(
    sessionId: string,
): Promise<SessionContextUsage | null> {
    try {
        const response = await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/context`,
        );
        if (!response.ok) {
            return null;
        }
        return (await response.json()) as SessionContextUsage;
    } catch {
        return null;
    }
}

export type SpeechStatus = {
    enabled: boolean;
    reason?: string | null;
    provider?: string | null;
    model?: string | null;
    recording?: boolean;
    /** Epoch ms the in-flight take started, when the backend is recording. */
    recording_since_ms?: number | null;
};

/** Whether the composer microphone button should show. Never throws. */
export async function getSpeechStatus(): Promise<SpeechStatus> {
    try {
        const response = await apiFetch("/api/speech/status");
        if (!response.ok) {
            return { enabled: false };
        }
        return (await response.json()) as SpeechStatus;
    } catch {
        return { enabled: false };
    }
}

/** Upload a client-recorded audio blob and return the transcript. */
export async function transcribeAudioBlob(blob: Blob): Promise<string> {
    const suffix =
        blob.type.includes("ogg") || blob.type.includes("opus")
            ? ".ogg"
            : blob.type.includes("mp4") || blob.type.includes("m4a")
              ? ".m4a"
              : blob.type.includes("wav")
                ? ".wav"
                : ".webm";
    const response = await apiFetch(
        `/api/speech/transcribe?suffix=${encodeURIComponent(suffix)}`,
        {
            method: "POST",
            headers: {
                "Content-Type": blob.type || "application/octet-stream",
            },
            body: blob,
        },
    );
    const payload = await parseJson<{ text: string }>(response);
    return payload.text ?? "";
}

export type TtsStatus = {
    enabled: boolean;
    reason?: string | null;
    provider?: string | null;
    voice?: string | null;
    model?: string | null;
    language?: string | null;
};

let ttsStatusPromise: Promise<TtsStatus> | null = null;

/** Cached for the page session: one request no matter how many messages mount. */
export function getTtsStatus(): Promise<TtsStatus> {
    if (!ttsStatusPromise) {
        ttsStatusPromise = fetchTtsStatus();
    }
    return ttsStatusPromise;
}

async function fetchTtsStatus(): Promise<TtsStatus> {
    try {
        const response = await apiFetch("/api/tts/status");
        if (!response.ok) {
            return { enabled: false };
        }
        return (await response.json()) as TtsStatus;
    } catch {
        return { enabled: false };
    }
}

/** Synthesize text to audio and return a playable object URL. Caller must revoke. */
export async function synthesizeTts(
    text: string,
    voice?: string,
    speed?: number,
): Promise<string> {
    const response = await apiFetch("/api/tts/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, voice, speed }),
    });
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    const blob = await response.blob();
    return URL.createObjectURL(blob);
}

/**
 * Record a session's model and reasoning level.
 *
 * One request, not two: an effort only means something next to the model it was
 * picked for, so the two are never written apart.
 */
export async function setSessionRoute(
    sessionId: string,
    route: NovaSessionRoute,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/route`,
        {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(route),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

type AgentScope = "user" | "project";

type AgentQueryOptions = {
    scope?: AgentScope;
    workspaceDir?: string | null;
};

function agentQuery(options: AgentQueryOptions = {}): string {
    const params: string[] = [];
    if (options.scope) {
        params.push(`scope=${encodeURIComponent(options.scope)}`);
    }
    if (options.workspaceDir) {
        params.push(
            `workspace_dir=${encodeURIComponent(options.workspaceDir)}`,
        );
    }
    return params.length > 0 ? `?${params.join("&")}` : "";
}

export async function updateAgent(
    key: string,
    data: {
        model: string;
        provider: string;
        /** Default level for new conversations; null clears it. */
        reasoningEffort?: string | null;
    },
    workspaceDir?: string | null,
): Promise<void> {
    const response = await apiFetch(
        `/api/agents/${encodeURIComponent(key)}${agentQuery({ workspaceDir })}`,
        {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                model: data.model,
                provider: data.provider,
                ...(data.reasoningEffort !== undefined
                    ? { reasoning_effort: data.reasoningEffort }
                    : {}),
            }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function listAgents(
    workspaceDir?: string | null,
): Promise<NovaAgent[]> {
    const payload = await parseJson<JsonResponse<NovaAgent>>(
        await apiFetch(`/api/agents${agentQuery({ workspaceDir })}`),
    );
    return payload.items;
}

export async function createAgent(
    payload: NovaAgentCreateRequest,
    options?: AgentQueryOptions,
): Promise<NovaAgent> {
    const response = await apiFetch(`/api/agents${agentQuery(options)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
    });
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as NovaAgent;
}

export async function importAgent(
    content: string,
    options?: AgentQueryOptions & { key?: string },
): Promise<{ agent: NovaAgent; warnings: string[] }> {
    const response = await apiFetch(
        `/api/agents/import${agentQuery(options)}`,
        {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                content,
                key: options?.key,
            }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    const payload = (await response.json()) as {
        agent: NovaAgent;
        warnings?: string[];
    };
    return { agent: payload.agent, warnings: payload.warnings ?? [] };
}

export async function deleteAgent(
    key: string,
    workspaceDir?: string | null,
): Promise<void> {
    const response = await apiFetch(
        `/api/agents/${encodeURIComponent(key)}${agentQuery({ workspaceDir })}`,
        {
            method: "DELETE",
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function getAgent(
    key: string,
    workspaceDir?: string | null,
): Promise<{
    model: string;
    provider: string;
    reasoning_effort?: string | null;
} | null> {
    const response = await apiFetch(
        `/api/agents/${encodeURIComponent(key)}${agentQuery({ workspaceDir })}`,
    );
    if (!response.ok) return null;
    return response.json();
}

const EMPTY_SLASH_COMMANDS: NovaSlashCommands = { commands: [], skills: [] };

const slashCommandsCache = new Map<string, Promise<NovaSlashCommands>>();

/**
 * The slash-menu catalog for a session/workspace, cached per key. Never
 * throws: a failed fetch degrades to an empty catalog so the composer keeps
 * working as plain text.
 */
export function fetchSlashCommands(options: {
    sessionId?: string | null;
    workspaceDir?: string | null;
}): Promise<NovaSlashCommands> {
    const params: string[] = [];
    if (options.sessionId) {
        params.push(`session_id=${encodeURIComponent(options.sessionId)}`);
    }
    if (options.workspaceDir) {
        params.push(
            `workspace_dir=${encodeURIComponent(options.workspaceDir)}`,
        );
    }
    const key = params.join("&");
    let cached = slashCommandsCache.get(key);
    if (!cached) {
        cached = (async (): Promise<NovaSlashCommands> => {
            try {
                const payload = await parseJson<NovaSlashCommands>(
                    await apiFetch(`/api/slash-commands?${key}`),
                );
                return {
                    commands: Array.isArray(payload.commands)
                        ? payload.commands
                        : [],
                    skills: Array.isArray(payload.skills) ? payload.skills : [],
                };
            } catch {
                return EMPTY_SLASH_COMMANDS;
            }
        })();
        slashCommandsCache.set(key, cached);
    }
    return cached;
}

export async function listSessions(options?: {
    archived?: "exclude" | "include" | "only";
}): Promise<NovaSessionSummary[]> {
    const archived = options?.archived;
    const query = archived ? `?archived=${archived}` : "";
    const payload = await parseJson<JsonResponse<NovaSessionSummary>>(
        await apiFetch(`/api/sessions${query}`),
    );
    return payload.items;
}

export type SessionSearchHit = {
    session_id: string;
    title: string | null;
    updated_at: number;
    snippet: string;
    workspace_dir?: string | null;
    project_id?: string | null;
};

/**
 * Full-text session search for the command palette. Never throws: any
 * failure (offline, 5xx) degrades to no hits so local title filtering
 * keeps working.
 */
export async function searchSessions(
    q: string,
    limit?: number,
): Promise<SessionSearchHit[]> {
    try {
        const params = new URLSearchParams({ q });
        if (limit != null) params.set("limit", String(limit));
        const payload = await parseJson<JsonResponse<SessionSearchHit>>(
            await apiFetch(`/api/sessions/search?${params.toString()}`),
        );
        return Array.isArray(payload.items) ? payload.items : [];
    } catch {
        return [];
    }
}

/**
 * Workspace file paths for the composer `@file` picker. Never throws:
 * a failed fetch degrades to no file suggestions.
 */
export async function listWorkspaceFiles(
    workspaceDir: string,
    q: string,
    limit?: number,
): Promise<string[]> {
    try {
        const params = new URLSearchParams({ workspace_dir: workspaceDir, q });
        if (limit != null) params.set("limit", String(limit));
        const payload = await parseJson<JsonResponse<string>>(
            await apiFetch(`/api/workspace/files?${params.toString()}`),
        );
        return Array.isArray(payload.items) ? payload.items : [];
    } catch {
        return [];
    }
}

export async function renameSession(
    sessionId: string,
    title: string,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}`,
        {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function setSessionWorkspace(
    sessionId: string,
    workspaceDir: string | null,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/workspace`,
        {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ workspace_dir: workspaceDir }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function setSessionPinned(
    sessionId: string,
    pinned: boolean,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/pinned`,
        {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pinned }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function setSessionArchived(
    sessionId: string,
    archived: boolean,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/archived`,
        {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ archived }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

/** The root session's plan for *sessionId*; never throws, empty on failure. */
export async function getSessionPlan(sessionId: string): Promise<NovaPlan> {
    try {
        const response = await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/plan`,
        );
        if (!response.ok) {
            return { goal: "", steps: [] };
        }
        return (await response.json()) as NovaPlan;
    } catch {
        return { goal: "", steps: [] };
    }
}

/** Plugin UI descriptors for host slots; never throws, [] on failure. */
/**
 * Fetch plugin contribution descriptors. Returns null on any failure so
 * callers can distinguish "no plugins" ([]) from "could not load" (null)
 * and keep the last good descriptor set on transient errors.
 */
export async function fetchPluginContributions(): Promise<
    NovaPluginContribution[] | null
> {
    try {
        const response = await apiFetch("/api/plugins/contributions");
        if (!response.ok) {
            return null;
        }
        const payload = (await response.json()) as JsonResponse<NovaPluginContribution>;
        return Array.isArray(payload.items) ? payload.items : [];
    } catch {
        return null;
    }
}

export async function listDirectory(
    path?: string | null,
): Promise<NovaDirectoryListing> {
    const query = path ? `?path=${encodeURIComponent(path)}` : "";
    return parseJson<NovaDirectoryListing>(
        await apiFetch(`/api/fs/list${query}`),
    );
}

export async function deleteSession(
    sessionId: string,
    deleteMemories = false,
): Promise<void> {
    const query = deleteMemories ? "?delete_memories=true" : "";
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}${query}`,
        { method: "DELETE" },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export type SessionExportFormat = "md" | "jsonl";

function exportFilenameFromResponse(
    response: Response,
    sessionId: string,
    format: SessionExportFormat,
): string {
    const disposition = response.headers.get("content-disposition") ?? "";
    const match =
        /filename="([^"]+)"/.exec(disposition) ??
        /filename=([^;]+)/.exec(disposition);
    const name = match?.[1]?.trim().replace(/^"|"$/g, "");
    return name || `${sessionId.slice(0, 8)}.${format}`;
}

/** Download the whole session (markdown by default) via a temporary anchor. */
export async function downloadSessionExport(
    sessionId: string,
    format: SessionExportFormat = "md",
): Promise<string> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/export?format=${format}`,
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    const filename = exportFilenameFromResponse(response, sessionId, format);
    const url = URL.createObjectURL(await response.blob());
    try {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
    } finally {
        URL.revokeObjectURL(url);
    }
    return filename;
}

export async function listMemories(): Promise<NovaMemoryRecord[]> {
    const payload = await parseJson<JsonResponse<NovaMemoryRecord>>(
        await apiFetch("/api/memories"),
    );
    return payload.items;
}

export async function listMemoriesBySession(
    sessionId: string,
): Promise<NovaMemoryRecord[]> {
    const payload = await parseJson<JsonResponse<NovaMemoryRecord>>(
        await apiFetch(
            `/api/memories?session_id=${encodeURIComponent(sessionId)}`,
        ),
    );
    return payload.items;
}

export async function deleteMemory(memoryId: string): Promise<void> {
    const response = await apiFetch(
        `/api/memories/${encodeURIComponent(memoryId)}`,
        { method: "DELETE" },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function approveCommand(options: {
    sessionId: string;
    requestId: string;
    approved: boolean;
    remember?: boolean;
}): Promise<boolean> {
    const response = await apiFetch(
        "/api/chat/approve" +
            `?session_id=${encodeURIComponent(options.sessionId)}`,
        {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                request_id: options.requestId,
                approved: options.approved,
                remember: options.remember ?? false,
            }),
        },
    );
    // 404 means the request was already consumed (a replayed ghost prompt).
    // Report it so the caller clears the stale dialog instead of leaving it up.
    return response.ok;
}

/**
 * Ask the server to stop whatever turn is live for a session.
 *
 * @param sessionId - Session whose turn should be interrupted.
 * @returns `true` when the server stopped a live turn, `false` when the server
 *   answered but had no live turn, `null` when the request itself failed.
 *   Never throws: a `null` result leaves a detached turn possibly running.
 */
export async function interruptChat(
    sessionId: string,
): Promise<boolean | null> {
    try {
        const response = await apiFetch("/api/chat/interrupt", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: sessionId }),
        });
        if (!response.ok) {
            return null;
        }
        const payload = await parseJson<{ interrupted: boolean }>(response);
        return payload.interrupted === true;
    } catch {
        return null;
    }
}

export type SteerChatResult = {
    status: string;
    position: number;
    item_id: string;
};

/**
 * Inject a message into a session's running (or idle) turn server-side.
 *
 * @param sessionId - Session the steer belongs to.
 * @param options - Expanded message, its display text, and its attachments.
 * @returns The server's `{status, position, item_id}` (the id is minted by
 *   the server and is the only handle that can cancel the steer), or `null`
 *   on any failure. Never throws: callers fall back to a local queue item.
 */
export async function steerChat(
    sessionId: string,
    options: {
        message: string;
        displayText?: string;
        attachments?: NovaAttachmentData[];
    },
): Promise<SteerChatResult | null> {
    try {
        const response = await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/steer`,
            {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    message: options.message,
                    display_text: options.displayText ?? null,
                    attachments: options.attachments ?? [],
                }),
            },
        );
        if (!response.ok) {
            return null;
        }
        return await parseJson<SteerChatResult>(response);
    } catch {
        return null;
    }
}

/**
 * Withdraw a steer that has not been delivered yet.
 *
 * @param sessionId - Session the steer belongs to.
 * @param itemId - Server-minted id returned by {@link steerChat}.
 * @returns `true` iff the server accepted the cancellation (404 once the
 *   steer was already delivered). Never throws.
 */
/**
 * Cancel a queued steer. Resolves the HTTP status (0 on network failure):
 * callers treat 404 ("not queued: already delivered") as gone, same as 2xx.
 */
export async function cancelSteerChat(
    sessionId: string,
    itemId: string,
): Promise<number> {
    try {
        const response = await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/steer/${encodeURIComponent(itemId)}`,
            { method: "DELETE" },
        );
        return response.status;
    } catch {
        return 0;
    }
}

export type EditMessageResult = {
    message_id: string;
    restored: string[];
    deleted: string[];
    skipped: string[];
    dropped_messages: number;
};

/**
 * Replace a user message's text server-side: later messages are dropped and
 * files are rolled back to the checkpoint that message's turn took. Does not
 * start a turn; the caller re-runs it (regenerate) after truncating locally.
 * Throws with the backend `detail` on failure (409 busy, 404, 400).
 */
export async function editMessage(
    sessionId: string,
    messageId: string,
    text: string,
): Promise<EditMessageResult> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/edit`,
        {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as EditMessageResult;
}

/** List a session's rewind points, newest first. Throws with the detail. */
export async function listCheckpoints(
    sessionId: string,
): Promise<NovaCheckpoint[]> {
    const payload = await parseJson<JsonResponse<NovaCheckpoint>>(
        await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/checkpoints`,
        ),
    );
    return payload.items;
}

/**
 * Restore a checkpoint's files and (unless `keepChat`) drop that user message
 * and everything after it. Throws with the detail on failure; 409 carries
 * `status = 409` on the error so callers can show a busy message.
 */
export async function restoreCheckpoint(
    sessionId: string,
    checkpointId: string,
    options: { force?: boolean; keepChat?: boolean } = {},
): Promise<NovaCheckpointRestoreReport> {
    const params = new URLSearchParams({
        force: String(options.force ?? false),
        keep_chat: String(options.keepChat ?? false),
    });
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/checkpoints/${encodeURIComponent(checkpointId)}/restore?${params.toString()}`,
        { method: "POST" },
    );
    if (!response.ok) {
        const error = new Error(
            await parseErrorMessage(response),
        ) as Error & { status?: number };
        error.status = response.status;
        throw error;
    }
    return (await response.json()) as NovaCheckpointRestoreReport;
}

export async function listMessages(
    sessionId: string,
): Promise<NovaMessageRecord[]> {
    const payload = await parseJson<JsonResponse<NovaMessageRecord>>(
        await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/messages`,
        ),
    );
    return payload.items;
}

export type NovaMessagePage = {
    items: NovaMessageRecord[];
    cursor: NovaMessageCursor;
};

/**
 * Fetch one page of history. Without `before`, the newest `limit` messages
 * ascending; with `before` (the oldest loaded message id), the page before
 * it. Distinct from the stream-resume sequence cursor in localStorage.
 */
export async function listMessagesPage(
    sessionId: string,
    options: { limit?: number; before?: string | null } = {},
): Promise<NovaMessagePage> {
    const params = new URLSearchParams();
    if (options.limit != null) {
        params.set("limit", String(options.limit));
    }
    if (options.before) {
        params.set("before", options.before);
    }
    const query = params.toString();
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/messages${
        query ? `?${query}` : ""
    }`;
    const payload = await parseJson<
        JsonResponse<NovaMessageRecord> & { cursor?: NovaMessageCursor }
    >(await apiFetch(path));
    return { items: payload.items, cursor: payload.cursor ?? null };
}

function emitFrame(
    frame: string,
    onEvent: (event: NovaStreamEvent) => void,
    onSequence?: (sequence: number) => void,
) {
    const { sequence, payload } = parseSseFrame(frame);
    if (sequence != null) {
        onSequence?.(sequence);
    }
    if (!payload) {
        return;
    }

    const event = JSON.parse(payload) as NovaStreamEvent;
    if (sequence != null && event.sequence == null) {
        event.sequence = sequence;
    }
    onEvent(event);
}

async function runStreamOnce(
    options: StreamChatOptions,
    resumeFromSequence: number | null,
    trackSequence: (sequence: number) => void,
    onEvent: (event: NovaStreamEvent) => void,
    sessionId: string | null,
): Promise<void> {
    // The first regenerate attempt targets the session route; a retry goes
    // through the normal chat endpoint with the saved cursor, because the
    // server keys the buffered frames by session either way.
    const regenerate =
        options.regenerate === true && resumeFromSequence == null;
    const path = regenerate
        ? `/api/sessions/${encodeURIComponent(sessionId ?? "")}/regenerate`
        : "/api/chat/stream";
    const response = await apiFetch(path, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
        },
        body: JSON.stringify(
            regenerate
                ? {
                      message: "",
                      provider: options.provider || undefined,
                      model: options.model || undefined,
                      reasoning_effort: options.reasoningEffort || undefined,
                      permission_mode: options.permissionMode || undefined,
                  }
                : {
                      message: options.message,
                      session_id: sessionId || undefined,
                      provider: options.provider || undefined,
                      model: options.model || undefined,
                      agent_key: options.agentKey || undefined,
                      reasoning_effort: options.reasoningEffort || undefined,
                      permission_mode: options.permissionMode || undefined,
                      workspace_dir: options.workspaceDir || undefined,
                      project_id: options.projectId || undefined,
                      attachments: options.attachments || [],
                      resume_from_seq: resumeFromSequence ?? undefined,
                  },
        ),
        signal: options.signal,
    });

    if (!response.ok) {
        const retryable = response.status >= 500 || response.status === 429;
        const error = new Error(await parseErrorMessage(response));
        if (!retryable) {
            (error as Error & { retryable?: boolean }).retryable = false;
        }
        throw error;
    }

    if (!response.body) {
        throw new Error("Stream response did not include a body.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
        const { done, value } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
            const frame = buffer.slice(0, boundary).trim();
            buffer = buffer.slice(boundary + 2);
            if (frame) {
                emitFrame(frame, onEvent, trackSequence);
            }
            boundary = buffer.indexOf("\n\n");
        }

        if (done) {
            const finalFrame = buffer.trim();
            if (finalFrame) {
                emitFrame(finalFrame, onEvent, trackSequence);
            }
            return;
        }
    }
}

export async function streamChat(options: StreamChatOptions): Promise<void> {
    if (options.signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
    }

    let cursor = options.resumeFromSequence ?? null;
    let lastSeen: number | null = cursor;
    // The server keys turns by session id. A fresh submit starts without one
    // and learns it from the session announcement mid-stream; retries must
    // carry the learned id, otherwise the server starts a second turn.
    let liveSessionId = options.sessionId ?? null;
    const trackSequence = (sequence: number) => {
        lastSeen = sequence;
        options.onSequence?.(sequence);
        if (liveSessionId) {
            setLastSequence(liveSessionId, sequence);
        }
    };
    const onStreamEvent = (event: NovaStreamEvent) => {
        const announced = extractSessionId(event);
        if (announced) {
            liveSessionId = announced;
        }
        options.onEvent(event);
    };

    let attempt = 0;
    for (;;) {
        try {
            await runStreamOnce(
                options,
                cursor,
                trackSequence,
                onStreamEvent,
                liveSessionId,
            );
            return;
        } catch (error) {
            if (isAbortError(error) || options.signal?.aborted) {
                throw error;
            }
            // No session announced and no frame seen: the turn may still be
            // alive server-side without an id we could resume. Re-posting
            // would silently clone it into a second session, so fail loudly.
            if (liveSessionId == null && lastSeen == null) {
                throw error;
            }
            const nonRetryable =
                error instanceof Error &&
                (error as Error & { retryable?: boolean }).retryable === false;
            if (nonRetryable || attempt >= STREAM_MAX_ATTEMPTS - 1) {
                throw error;
            }
            cursor = lastSeen;
            await sleepMs(streamBackoffDelayMs(attempt), options.signal);
            attempt += 1;
        }
    }
}

export async function listProjects(): Promise<NovaProject[]> {
    const payload = await parseJson<JsonResponse<NovaProject>>(
        await apiFetch("/api/projects"),
    );
    return payload.items;
}

export async function createProject(
    name: string | null,
    path: string | null,
): Promise<NovaProject> {
    const response = await apiFetch("/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, path }),
    });
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as NovaProject;
}

export async function resolveProject(
    path: string,
    name?: string | null,
): Promise<NovaProject> {
    const response = await apiFetch("/api/projects/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path, name: name ?? null }),
    });
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as NovaProject;
}

export async function updateProject(
    projectId: string,
    fields: { name?: string; path?: string | null },
): Promise<NovaProject> {
    const response = await apiFetch(
        `/api/projects/${encodeURIComponent(projectId)}`,
        {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(fields),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
    return (await response.json()) as NovaProject;
}

export async function deleteProject(projectId: string): Promise<void> {
    const response = await apiFetch(
        `/api/projects/${encodeURIComponent(projectId)}`,
        { method: "DELETE" },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

export async function setSessionProject(
    sessionId: string,
    projectId: string | null,
): Promise<void> {
    const response = await apiFetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/project`,
        {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ project_id: projectId }),
        },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

// ── Schedules ────────────────────────────────────────────────────────

export async function listSchedules(): Promise<NovaScheduleJob[]> {
    const payload = await parseJson<{ schedules: NovaScheduleJob[] }>(
        await apiFetch("/api/schedules"),
    );
    return Array.isArray(payload.schedules) ? payload.schedules : [];
}

export async function createSchedule(
    payload: NovaScheduleCreateRequest,
): Promise<NovaScheduleJob> {
    const body = await parseJson<{ schedule: NovaScheduleJob }>(
        await apiFetch("/api/schedules", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        }),
    );
    return body.schedule;
}

export async function updateSchedule(
    id: string,
    patch: NovaScheduleUpdateRequest,
): Promise<NovaScheduleJob> {
    const body = await parseJson<{ schedule: NovaScheduleJob }>(
        await apiFetch(`/api/schedules/${encodeURIComponent(id)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
        }),
    );
    return body.schedule;
}

export async function deleteSchedule(id: string): Promise<void> {
    const response = await apiFetch(
        `/api/schedules/${encodeURIComponent(id)}`,
        { method: "DELETE" },
    );
    if (!response.ok) {
        throw new Error(await parseErrorMessage(response));
    }
}

// ── Loops ────────────────────────────────────────────────────────────

export async function listLoops(): Promise<NovaLoop[]> {
    const payload = await parseJson<{ loops: NovaLoop[] }>(
        await apiFetch("/api/loops"),
    );
    return Array.isArray(payload.loops) ? payload.loops : [];
}

export async function updateLoop(
    sessionId: string,
    action: NovaLoopAction,
): Promise<NovaLoop | null> {
    const body = await parseJson<{ loop: NovaLoop | null }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/loop`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action }),
        }),
    );
    return body.loop ?? null;
}

export async function getSessionLoop(
    sessionId: string,
): Promise<NovaLoop | null> {
    const body = await parseJson<{ loop: NovaLoop | null }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/loop`),
    );
    return body.loop ?? null;
}

export async function setLoop(
    sessionId: string,
    payload: NovaLoopSetPayload,
): Promise<NovaLoop> {
    const body = await parseJson<{ loop: NovaLoop }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/loop`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        }),
    );
    return body.loop;
}

/** Force one compaction pass; `compacted` is false when history is too short. */
export async function compactSession(
    sessionId: string,
): Promise<{ compacted: boolean }> {
    return parseJson<{ compacted: boolean }>(
        await apiFetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/compact`,
            { method: "POST" },
        ),
    );
}

// ── Goal ─────────────────────────────────────────────────────────────

export async function getGoal(sessionId: string): Promise<NovaGoal | null> {
    const body = await parseJson<{ goal: NovaGoal | null }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/goal`),
    );
    return body.goal ?? null;
}

export async function postGoalAction(
    sessionId: string,
    action: NovaGoalAction,
    objective?: string,
): Promise<NovaGoal | null> {
    const body = await parseJson<{ goal: NovaGoal | null }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/goal`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, objective: objective ?? null }),
        }),
    );
    return body.goal ?? null;
}

export async function setGoal(
    sessionId: string,
    objective: string,
): Promise<NovaGoal | null> {
    return postGoalAction(sessionId, "set", objective);
}

export async function pauseGoal(sessionId: string): Promise<NovaGoal | null> {
    return postGoalAction(sessionId, "pause");
}

export async function resumeGoal(sessionId: string): Promise<NovaGoal | null> {
    return postGoalAction(sessionId, "resume");
}

export async function clearGoal(sessionId: string): Promise<NovaGoal | null> {
    return postGoalAction(sessionId, "clear");
}

/** Ask a side question against a session's history; nothing is stored. */
export async function askBtw(
    sessionId: string,
    question: string,
): Promise<string> {
    const body = await parseJson<{ answer: string }>(
        await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/btw`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ question }),
        }),
    );
    return body.answer ?? "";
}

/** Review, discussion and inline comments on the current branch's PR. */
export async function fetchPrComments(
    sessionId: string,
): Promise<NovaPrCommentsResult> {
    return postJson<NovaPrCommentsResult>("/api/git/pr-comments", {
        session_id: sessionId,
    });
}

export async function runScheduleNow(id: string): Promise<string> {
    const body = await parseJson<{ ok: boolean; task_id: string }>(
        await apiFetch(`/api/schedules/${encodeURIComponent(id)}/run`, {
            method: "POST",
        }),
    );
    return body.task_id;
}

/** Branch, upstream distance and changed files of a session's workspace. */
export async function getGitStatus(
    sessionId: string,
): Promise<NovaGitStatus> {
    return parseJson<NovaGitStatus>(
        await apiFetch(
            `/api/git/status?session_id=${encodeURIComponent(sessionId)}`,
        ),
    );
}

/** Unified diff against HEAD (one path when given); truncated server-side. */
export async function getGitDiff(
    sessionId: string,
    path?: string,
): Promise<NovaGitDiff> {
    const params = new URLSearchParams({ session_id: sessionId });
    if (path) {
        params.set("path", path);
    }
    return parseJson<NovaGitDiff>(
        await apiFetch(`/api/git/diff?${params.toString()}`),
    );
}
