/** Nova backend API types (ported from frontend/src/types/nova.ts, without the assistant-ui dependency) */

export type ReadonlyJSONValue =
    string | number | boolean | null | ReadonlyJSONObject | ReadonlyJSONValue[];

export interface ReadonlyJSONObject {
    readonly [key: string]: ReadonlyJSONValue;
}

export type NovaJsonObject = ReadonlyJSONObject;
export type NovaJsonValue = ReadonlyJSONValue;

/** The route a conversation was last run with. */
export type NovaSessionRoute = {
    provider: string | null;
    model: string | null;
    reasoning_effort: string | null;
};

export type NovaSessionSummary = {
    id: string;
    title: string | null;
    updated_at: number;
    agent_key: string;
    /** Set on a copy: the session it was forked from. */
    forked_from?: string | null;
    fork_point_message_id?: string | null;
};

export type NovaProjectRecord = {
    id: string;
    name: string;
    path: string | null;
    created_at: number;
    updated_at: number;
};

export type NovaMessageRecord = {
    id: string;
    session_id: string;
    role: "user" | "assistant" | "tool";
    content: string;
    tool_call_id: string | null;
    tool_calls: NovaJsonObject[];
    time_created: number;
    images?: string[] | null;
    /** Text to render in the transcript; `content` is what the model read. */
    display_text?: string | null;
    reasoning_content?: string | null;
    reasoning_elapsed_ms?: number | null;
    group_id?: string | null;
    error?: string | null;
    /** Server-set marker for messages the user did not type (e.g. subagent). */
    variant?: string | null;
};

export type NovaModelRecord = {
    id: string;
    provider: string;
    provider_name: string;
    model: string;
    label: string;
    tools: boolean;
    /** Reasoning levels this model offers; empty means none. */
    efforts: string[];
    /** Context window Nova plans against, resolved from config, the provider,
     *  models.dev, then the family table. */
    context?: number | null;
};

/** A tool the server advertised that the agent cannot call, and why. */
export type NovaMcpSkippedTool = { tool: string; reason: string };

/** A pending approval in the shape the live SSE frame carries. */
export type NovaPendingApproval = {
    sessionId: string;
    requestId: string;
    command: string;
    description: string;
    toolName: string;
    rememberable: boolean;
    family: string;
    target: string;
    scriptScoped: boolean;
    dangerous: boolean;
    workspace: string;
};

/** Prompts a session is waiting on, fetched without the live stream. */
export type NovaPendingPrompts = {
    approvals: NovaPendingApproval[];
    /** Native `ask_user` questions; the stream parser normalizes them. */
    ask: unknown[] | null;
};

/** Per-session prompt counts for the session picker. */
export type NovaPendingSummary = Record<
    string,
    { approvals: number; ask: boolean }
>;

/** Branch and changed files of a session workspace. */
export type NovaGitStatus = {
    branch: string;
    ahead: number;
    behind: number;
    files: { path: string; status: string; staged: boolean }[];
};

/** A unified diff, already truncated by the backend when it is huge. */
export type NovaGitDiff = {
    diff: string;
    truncated: boolean;
};

/** The files a commit would include, plus the message the model proposed. */
export type NovaCommitPlan = {
    files: { path: string; status: string; staged: boolean }[];
    message: string;
    /** False when the message is a placeholder the model did not write. */
    generated?: boolean;
    truncated: boolean;
};

export type NovaCommitResult = {
    commit: string;
    message: string;
    files: number;
};

export type NovaReviewResult = {
    review: string;
    truncated: boolean;
};

export type NovaPrComment = {
    author: string;
    kind: "comment" | "review" | string;
    state?: string | null;
    body: string;
    path?: string | null;
    line?: number | null;
    url: string;
    created_at: string;
};

export type NovaPrCommentsResult = {
    number: number | null;
    title: string;
    url: string;
    state: string;
    comments: NovaPrComment[];
    truncated: boolean;
    review_comments_error: string;
};

/** One configured MCP server. Credential values are never sent, only their keys. */
export type NovaMcpServer = {
    name: string;
    transport: string;
    command: string;
    args: string[];
    url: string;
    env_keys: string[];
    header_keys: string[];
    /** Null until a toolset was built: "not loaded yet" is not "offers nothing". */
    loaded_tools: string[] | null;
    skipped_tools: NovaMcpSkippedTool[] | null;
    error: string | null;
    /** Winning layer's scope; absent on older responses. */
    scope?: string;
    /** False for a project server under an untrusted project layer. */
    active?: boolean;
};

/** One server's stored-token state from the auth status endpoint. */
export type NovaMcpAuthState = "none" | "valid" | "expired";

export type NovaMcpAuthStatus = {
    state: NovaMcpAuthState;
    expires_at: number | null;
};

/** One stored memory. */
export type NovaMemory = {
    id: string;
    key: string;
    scope: string;
    memory_type: string;
    summary: string;
    content: string;
    tags: string[];
    session_id: string | null;
    created_at: number;
    updated_at: number;
};

/** One background task owned by a session. */
export type NovaTask = {
    task_id: string;
    kind: string;
    session_id: string;
    label: string;
    status: string;
    background: boolean;
    created_at_ms: number;
    started_at_ms: number | null;
    finished_at_ms: number | null;
    timeout_seconds: number | null;
    exit_code: number | null;
    output_bytes: number;
    output_truncated: boolean;
    result: string;
    error: string | null;
    progress: number | null;
    progress_message: string | null;
    last_activity_at_ms: number | null;
    /** Only the list endpoint fills this (a 1200-char tail). */
    output_preview?: string;
    metadata: Record<string, unknown>;
};

/** One turn whose files can be put back. */
export type NovaCheckpoint = {
    checkpoint_id: string;
    label: string;
    created_at: number;
    files: number;
    skipped: number;
};

export type NovaRestoreReport = {
    restored: string[];
    deleted: string[];
    skipped: { path: string; reason: string }[];
    dropped_messages: number;
    chat_truncated: boolean;
};

/** What an edited question cost: the files put back and the messages dropped. */
export type NovaEditReport = {
    message_id: string;
    restored: string[];
    deleted: string[];
    skipped: { path: string; reason: string }[];
    dropped_messages: number;
};

/** One scheduled job. Timestamps are ISO strings from the wire contract. */
export type NovaScheduleJob = {
    id: string;
    name: string;
    prompt: string;
    kind: "cron" | "interval" | "once";
    cron_expr: string;
    interval_minutes: number | null;
    run_at: string;
    enabled: boolean;
    session_id: string;
    agent_key: string;
    next_run_at: string | null;
    last_run_at: string | null;
    last_status: string;
    last_error: string;
    created_at: number;
};

/** One approval the user kept, for this workspace only. */
export type NovaSavedGrant = {
    rule: string;
    family: string;
    digest: string;
    created_at: number;
};

/** The permission policy configured on the backend (read-only). */
export type NovaPermissionPolicy = {
    mode: string;
    path: string;
    /** False when no permissions file exists yet (built-in defaults apply). */
    configured: boolean;
    block_reads_outside_workspace: boolean;
    shell_allow: string[];
    shell_ask: { description: string; match: string }[];
    shell_disable: string[];
    tools: { name: string; effect: string }[];
    /** Remembered approvals for the workspace the policy was asked about. */
    saved_grants: NovaSavedGrant[];
};

export type NovaProviderRecord = {
    key: string;
    name: string;
    type: string;
    /** A key Nova stores for the machine; a config-only provider is not this. */
    authenticated?: boolean;
};

export type NovaAgentRecord = {
    key: string;
    name: string;
    description: string;
    model: string;
    provider: string;
    provider_name?: string;
    model_name?: string;
    tools: string | null;
    workspace_dir: string | null;
    mode?: "primary" | "subagent";
    kind?: "main" | "sub";
    parents?: string[];
    source?: "builtin" | "user" | "project";
    editable_fields?: string[];
    hidden?: boolean;
    created_at: number;
    updated_at: number;
};

export type NovaAgentCreateRequest = {
    key: string;
    name: string;
    description?: string;
    model?: string;
    provider?: string;
    tools?: string[];
    mode?: "primary" | "subagent";
    posture?: "full" | "read_only";
};

export type NovaProviderPreset = {
    id: string;
    label: string;
    type: string;
    base_url: string;
    key_env: string | null;
    note: string;
    /** An endpoint the user declared themselves; nothing polls it for models. */
    custom?: boolean;
};

export type NovaProviderCreateRequest = {
    key: string;
    type: string;
    name: string;
    base_url: string;
    api_key: string;
    /** The endpoint is the user's own, so no model list is read from it. */
    custom?: boolean;
};

export type NovaModelCreateRequest = {
    provider: string;
    model: string;
    label: string;
    tools: boolean;
};

export type NovaAttachmentContent = {
    type: string;
    [key: string]: NovaJsonValue | undefined;
};

export type NovaAttachmentData = {
    id: string;
    type: string;
    name: string;
    contentType?: string;
    content: NovaAttachmentContent[];
};

export type NovaStreamEvent = {
    type: string;
    data?: NovaJsonObject;
    delta?: string;
    errorText?: string;
    toolCallId?: string;
    toolName?: string;
    input?: NovaJsonObject;
    output?: NovaJsonValue;
    elapsedMs?: number;
};

/** One model's share of a usage report. */
export type NovaStatsModel = {
    model: string;
    input: number;
    output: number;
    cache_read: number;
    messages: number;
    /** Absent when the catalogue states no price for this model. */
    cost?: number;
};

/** Usage totals: exact tokens, estimated cost. */
export type NovaStats = {
    scope: "session" | "all";
    days: number | null;
    since: number | null;
    tokens: {
        input: number;
        output: number;
        cache_read: number;
        total: number;
    };
    cost: {
        total: number;
        /** False when at least one model had no known price. */
        priced: boolean;
        unpriced_models: number;
    };
    messages: number;
    by_model: NovaStatsModel[];
    session: {
        turns: number;
        messages: number;
        started_at: number;
        updated_at: number;
    } | null;
};
