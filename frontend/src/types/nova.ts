import type {
    ReadonlyJSONObject,
    ReadonlyJSONValue,
} from "assistant-stream/utils";

export type NovaJsonObject = ReadonlyJSONObject;
export type NovaJsonValue = ReadonlyJSONValue;

export type NovaSessionSummary = {
    id: string;
    title: string | null;
    updated_at: number;
    agent_key: string;
    workspace_dir: string | null;
    pinned: boolean;
    archived?: boolean;
    project_id: string | null;
};

/** How a scheduled job recurs: cron expression, fixed interval, or once. */
export type NovaScheduleKind = "cron" | "interval" | "once";

/** The last recorded run outcome; "" means it never ran. */
export type NovaScheduleLastStatus =
    | "running"
    | "succeeded"
    | "failed"
    | "skipped"
    | "missed"
    | "";

export type NovaScheduleJob = {
    id: string;
    name: string;
    prompt: string;
    kind: NovaScheduleKind;
    cron_expr: string;
    interval_minutes: number | null;
    run_at: string;
    enabled: boolean;
    session_id: string;
    agent_key: string;
    next_run_at: string | null;
    last_run_at: string | null;
    last_status: NovaScheduleLastStatus;
    last_error: string;
    created_at: number;
};

export type NovaLoopMode = "fixed" | "selfpace";

export type NovaLoopStatus =
    | "active"
    | "paused"
    | "complete"
    | "exhausted"
    | "expired";

export type NovaLoopLastStatus = "" | "running" | "ok" | "error";

export type NovaLoopAction = "pause" | "resume" | "stop";

/** Body of a loop `set` POST; mirrors the TUI `LoopSetPayload` parse output. */
export type NovaLoopSetPayload = {
    action: "set";
    prompt: string;
    interval_seconds: number | null;
    times_limit: number | null;
    until_condition?: string;
    until_command?: string;
    forever?: boolean;
    later?: boolean;
};

export type NovaGoalAction = "set" | "pause" | "resume" | "clear";

/** Session goal as returned by `GET|POST /api/sessions/{id}/goal` (`{goal}`). */
export type NovaGoal = {
    id: string;
    objective: string;
    status: string;
    reason: string;
    rounds: number;
    max_rounds: number;
    stalls: number;
    updated_at: number;
    token_budget: number | null;
    tokens_used: number;
    parse_failures: number;
    transport_failures: number;
    gates?: {
        command: string;
        timeout_seconds: number;
        max_retries: number;
        attempts: number;
        last_exit_code: number | null;
        last_output_tail: string;
    }[];
    contract?: {
        outcome: string;
        verification: string;
        constraints: string;
        boundaries: string;
        stop_when: string;
    };
    waiting_on_pid?: number | null;
    waiting_on_session?: string | null;
    waiting_until?: number;
    waiting_reason?: string;
    waiting_since?: number;
    blocker_checks?: number;
    next_blocker_check_at?: number;
};

/** One comment on the current branch's PR; `kind`/`state` are shown as-is. */
export type NovaPrComment = {
    author: string;
    kind: string;
    state?: string | null;
    body: string;
    path?: string | null;
    line?: number | null;
    url: string;
    created_at: string;
};

/** `POST /api/git/pr-comments` reply for the current branch's PR. */
export type NovaPrCommentsResult = {
    number: number | null;
    title: string;
    url: string;
    state: string;
    comments: NovaPrComment[];
    truncated: boolean;
    review_comments_error?: string | null;
};

/** One changed file in `GET /api/git/status`; `status` is the porcelain code. */
export type NovaGitFile = {
    path: string;
    status: string;
    staged: boolean;
};

/** Branch, upstream distance and changed files of a session workspace. */
export type NovaGitStatus = {
    branch: string;
    ahead: number;
    behind: number;
    files: NovaGitFile[];
};

/** `GET /api/git/diff` reply; `diff` is already truncated by the backend. */
export type NovaGitDiff = {
    diff: string;
    truncated: boolean;
};

/** One rewind point of a session. `files`/`skipped` are path lists or counts. */
export type NovaCheckpoint = {
    checkpoint_id: string;
    label: string;
    created_at: number;
    files: string[] | number;
    skipped: string[] | number;
};

/** `POST /api/sessions/{id}/checkpoints/{checkpoint_id}/restore` reply. */
export type NovaCheckpointRestoreReport = {
    restored: string[];
    deleted: string[];
    skipped: (string | { path: string; reason?: string })[];
    dropped_messages: number;
    chat_truncated: boolean;
};

export type NovaLoop = {
    id: string;
    session_id: string;
    prompt: string;
    mode: NovaLoopMode;
    interval_seconds: number | null;
    ticks: number;
    max_ticks: number;
    times_limit: number | null;
    until_condition: string;
    until_command: string;
    forever: boolean;
    status: NovaLoopStatus;
    next_run_at: number | null;
    last_run_at: number | null;
    last_status: NovaLoopLastStatus;
    last_error: string;
    quiet_streak: number;
    created_at: number;
    updated_at: number;
    expires_at: number | null;
};

export type NovaScheduleCreateRequest = {
    name: string;
    prompt: string;
    kind: NovaScheduleKind;
    cron_expr?: string;
    interval_minutes?: number;
    run_at?: string;
    session_id: string;
    agent_key?: string;
};

export type NovaScheduleUpdateRequest = {
    name?: string;
    prompt?: string;
    kind?: NovaScheduleKind;
    cron_expr?: string;
    interval_minutes?: number;
    run_at?: string;
    session_id?: string;
    agent_key?: string;
    enabled?: boolean;
};

export type NovaProject = {
    id: string;
    name: string;
    path: string | null;
    created_at: number;
    updated_at: number;
};

export type NovaDirectoryEntry = {
    name: string;
    path: string;
};

export type NovaDirectoryListing = {
    path: string;
    parent: string | null;
    entries: NovaDirectoryEntry[];
};

/** Paging cursor for a messages page: `previous` is the oldest loaded
 *  message id when an older page exists, else null. `next` is reserved. */
export type NovaMessageCursor = {
    previous: string | null;
    next: null;
} | null;

export type NovaMessageRecord = {
    id: string;
    session_id: string;
    role: "user" | "assistant" | "tool";
    content: string;
    tool_call_id: string | null;
    tool_calls: NovaJsonObject[];
    time_created: number;
    images?: string[] | null;
  /** Text to render instead of `content`; `content` is the model-facing text. */
  display_text?: string | null;
    reasoning_content?: string | null;
    reasoning_elapsed_ms?: number | null;
    group_id?: string | null;
    error?: string | null;
    variant?: string | null;
};

export type NovaModelRecord = {
    id: string;
    provider: string;
    provider_name: string;
    model: string;
    label: string;
    tools: boolean;
    /** Reasoning levels this model accepts; empty means it offers none. */
    efforts: string[];
    /** Context window Nova plans against, resolved from config, the provider,
     *  models.dev, then the family table. */
    context?: number | null;
};

/** The model a session runs with, restored when the session is reopened. */
export type NovaSessionRoute = {
    provider: string | null;
    model: string | null;
    reasoning_effort: string | null;
};

export type NovaProviderRecord = {
    key: string;
    name: string;
    type: string;
    base_url: string;
    has_api_key: boolean;
    /** A key Nova stores for the machine; a config-only provider is not this. */
    authenticated?: boolean;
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

/** How an MCP server is reached: a local subprocess, or a remote endpoint. */
export type McpTransportKind = "stdio" | "http";

/**
 * A configured MCP server, as the settings list shows it.
 *
 * Secret values are withheld by the server: `envKeys` / `headerKeys` carry the
 * names of what is set, never the values, so rendering the list never needs a
 * credential to cross the wire. Editing a value means re-entering it.
 *
 * `loadedTools` / `skippedTools` describe what an agent can actually call, under
 * the namespaced names the model sees. Both are null until a toolset has been
 * built — which is not the same as empty, and not something to render as a
 * problem.
 */
export type NovaMcpServerRecord = {
    name: string;
    transport: McpTransportKind;
    command: string;
    args: string[];
    url: string;
    env_keys: string[];
    header_keys: string[];
    /** The layer the winning config came from; absent on older responses. */
    scope?: McpScope;
    /** False only for a project server under an untrusted project layer. */
    active?: boolean;
    /** OAuth as configured, minus the secret; absent on older responses. */
    oauth_client_id?: string;
    oauth_authorization_endpoint?: string;
    oauth_token_endpoint?: string;
    oauth_scopes?: string[];
    oauth_has_client_secret?: boolean;
    loaded_tools: string[] | null;
    skipped_tools: { tool: string; reason: string }[] | null;
    /** Set when the server could not be connected at all. */
    error: string | null;
};

/** One server's stored-token state from the auth status endpoint. */
export type NovaMcpAuthState = "none" | "valid" | "expired";

export type NovaMcpAuthStatus = {
    state: NovaMcpAuthState;
    expires_at: number | null;
};

/** One env var or header: a name and a value. */
export type McpKeyValue = {
    key: string;
    value: string;
};

/** The layer a server is written to / read from. */
export type McpScope = "user" | "project" | "local";

/** The form's payload, for add, update and test alike. */
export type NovaMcpServerInput = {
    scope: McpScope;
    name: string;
    command: string;
    args: string[];
    env: McpKeyValue[];
    url: string;
    headers: McpKeyValue[];
};

/** What a connection test found, or why it failed. */
export type NovaMcpTestResult = {
    ok: boolean;
    server_name: string;
    server_version: string;
    tool_count: number;
    tool_names: string[];
    error: string;
};

export type NovaProviderUpdateRequest = {
    name?: string;
    type?: string;
    base_url?: string;
    api_key?: string;
};

export type NovaModelUpdateRequest = {
    label?: string;
    tools?: boolean;
};

export type NovaAgentKind = "main" | "sub";

export type NovaAgentPosture = "read_only" | "full";

export type NovaAgentMode = "primary" | "subagent";

export type NovaAgent = {
    key: string;
    name: string;
    description: string;
    model: string;
    provider: string;
    /** Default reasoning level for new conversations on this agent. */
    reasoning_effort?: string | null;
    tools?: string | string[] | null;
    posture?: NovaAgentPosture;
    parents?: string[];
    source?: "builtin" | "user" | "project";
    hidden?: boolean;
    workspace_dir?: string | null;
    created_at: number;
    updated_at: number;
    kind: NovaAgentKind;
    mode: NovaAgentMode;
    editable_fields: string[];
};

export type NovaAgentCreateRequest = {
    key: string;
    name: string;
    description?: string;
    model?: string;
    provider?: string;
    tools?: string[];
    workspace_dir?: string;
    posture?: string;
    mode?: NovaAgentMode;
};

export type NovaThreadSummary = {
    id: string;
    title: string;
    status: "regular";
    workspace_dir: string | null;
    pinned: boolean;
    archived?: boolean;
    updated_at: number;
    project_id: string | null;
    agent_key: string;
};

export type NovaBackgroundTaskStatus =
    | "queued"
    | "running"
    | "succeeded"
    | "failed"
    | "cancelled"
    | "timed_out"
    | "interrupted";

export type NovaBackgroundTask = {
    task_id: string;
    kind: string;
    session_id: string;
    label: string;
    status: NovaBackgroundTaskStatus;
    background: boolean;
    created_at_ms: number;
    started_at_ms: number | null;
    finished_at_ms: number | null;
    timeout_seconds: number;
    exit_code: number | null;
    output_bytes: number;
    output_truncated: boolean;
    output_preview?: string;
    output_tail?: string;
    result: string;
    error: string | null;
    progress: number | null;
    progress_message: string | null;
    last_activity_at_ms: number | null;
    metadata?: Record<string, unknown>;
};

export type NovaMemoryRecord = {
    id: string;
    key: string;
    scope: "user" | "project" | "session";
    memory_type: "fact" | "preference" | "decision" | "context";
    summary: string;
    content: string;
    tags: string[];
    session_id: string | null;
    created_at: number;
    updated_at: number;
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

/** A custom slash command discovered from `.nova/commands/`. */
export type NovaSlashCommand = {
    name: string;
    description: string;
    body: string;
    scope: string;
};

/** A skill exposed as a slash command. */
export type NovaSlashSkill = {
    id: string;
    name: string;
    description: string;
    body: string;
    scope: string;
};

/** The slash-menu catalog for one workspace/session. */
export type NovaSlashCommands = {
    commands: NovaSlashCommand[];
    skills: NovaSlashSkill[];
};

export type NovaPlanStep = {
    id: string;
    content: string;
    status: string;
    deps?: string[];
    owner?: string;
    write_scope?: string[];
    verify?: string;
    note?: string;
};

export type NovaPlan = {
    root_session_id?: string;
    goal: string;
    steps: NovaPlanStep[];
};

/** Data source for a generic plugin panel: plugin-relative proxy route. */
export type NovaPluginContributionData = {
    route: string;
    refresh_on?: string;
};

/** One action a generic plugin panel can run through the proxy. */
export type NovaPluginContributionAction = {
    id: string;
    label: string;
    route: string;
    method: string;
    scope?: string;
};

/** One plugin UI descriptor from `GET /api/plugins/contributions`. */
export type NovaPluginContribution = {
    plugin: string;
    id: string;
    client: "both" | "gui" | "tui";
    slot: string;
    order: number;
    kind: string;
    props?: Record<string, unknown>;
    data?: NovaPluginContributionData;
    actions?: NovaPluginContributionAction[];
    /** Code entrypoint URLs; `gui` looks like `/api/plugins/<plugin>/_entrypoint/gui`. */
    entrypoints?: { gui?: string; tui?: string };
    /** Client-safe plugin options (sensitive values excluded server-side). */
    options?: Record<string, unknown>;
};

export type NovaStreamEvent = {
    type: string;
    /** SSE `id:` sequence assigned by the backend stream buffer. Absent when
     * the backend did not frame the chunk (e.g. older servers). Used for
     * refresh-resume (`resume_from_seq`) and replay dedup. */
    sequence?: number;
    data?: NovaJsonObject;
    delta?: string;
    errorText?: string;
    toolCallId?: string;
    toolName?: string;
    input?: NovaJsonObject;
    output?: NovaJsonValue;
    elapsedMs?: number;
};
