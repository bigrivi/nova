import { startTransition, useEffect, useRef, useState } from "react";

import { subscribeToUnauthorized } from "../../lib/auth";
import {
    getAgent,
    listModels,
    listProjects,
    listProviders,
    listSessions,
} from "../../lib/nova-api";
import { toThreadSummary } from "../../lib/thread-summary";
import type {
    NovaModelRecord,
    NovaProject,
    NovaProviderRecord,
    NovaThreadSummary,
} from "../../types/nova";

export interface BootstrapSetters {
    setModels: (models: NovaModelRecord[]) => void;
    setProviders: (providers: NovaProviderRecord[]) => void;
    setThreads: (threads: NovaThreadSummary[]) => void;
    setProjects: (projects: NovaProject[]) => void;
    setSelectedModelId: (modelId: string) => void;
    /** Adopt the agent's stored level, so a new chat opens on it. */
    setReasoningEffort: (effort: string | null) => void;
}

export interface BootstrapControls {
    authRequired: boolean;
    setAuthRequired: (required: boolean) => void;
    reload: () => void;
}

/**
 * Load all first-paint data in one settled batch so a single failing endpoint
 * (an older backend without /api/projects, a transient error) never blanks the
 * shell, preselect the main agent's model, and reset an unknown stored agent
 * key. Also wires the unauthorized subscription and exposes a reload used after
 * login.
 */
export function useBootstrap(setters: BootstrapSetters): BootstrapControls {
    const [authRequired, setAuthRequired] = useState(false);
    const bootstrapRef = useRef<() => void>(() => {});
    const settersRef = useRef(setters);

    useEffect(() => {
        settersRef.current = setters;
    });

    useEffect(() => {
        let cancelled = false;

        async function bootstrap() {
            try {
                const [
                    modelsResult,
                    providersResult,
                    sessionsResult,
                    projectsResult,
                    agentResult,
                ] = await Promise.allSettled([
                    listModels(),
                    listProviders(),
                    listSessions(),
                    listProjects(),
                    getAgent("main"),
                ]);

                if (cancelled) {
                    return;
                }

                const availableModels =
                    modelsResult.status === "fulfilled" ? modelsResult.value : [];
                const availableProviders =
                    providersResult.status === "fulfilled"
                        ? providersResult.value
                        : [];
                const savedSessions =
                    sessionsResult.status === "fulfilled"
                        ? sessionsResult.value
                        : [];
                const savedProjects =
                    projectsResult.status === "fulfilled"
                        ? projectsResult.value
                        : [];
                for (const result of [
                    modelsResult,
                    providersResult,
                    sessionsResult,
                    projectsResult,
                ]) {
                    if (result.status === "rejected") {
                        console.error("Bootstrap request failed:", result.reason);
                    }
                }

                const setters = settersRef.current;

                // Best-effort model preselect; an unavailable /api/agents/main
                // is ignored so the shell still boots.
                const agent =
                    agentResult.status === "fulfilled"
                        ? agentResult.value
                        : null;
                if (agent?.provider && agent?.model) {
                    const modelId = `${agent.provider}:${agent.model}`;
                    if (availableModels.some((m) => m.id === modelId)) {
                        setters.setSelectedModelId(modelId);
                    }
                }
                if (agent?.reasoning_effort !== undefined) {
                    setters.setReasoningEffort(agent.reasoning_effort ?? null);
                }

                startTransition(() => {
                    setters.setModels(availableModels);
                    setters.setProviders(availableProviders);
                    setters.setThreads(savedSessions.map(toThreadSummary));
                    setters.setProjects(savedProjects);
                });
            } catch (error) {
                if (!cancelled) {
                    console.error(error);
                }
            }
        }

        bootstrapRef.current = () => {
            cancelled = false;
            void bootstrap();
        };
        void bootstrap();

        return () => {
            cancelled = true;
            bootstrapRef.current = () => {};
        };
    }, []);

    useEffect(() => subscribeToUnauthorized(() => setAuthRequired(true)), []);

    return {
        authRequired,
        setAuthRequired,
        reload: () => bootstrapRef.current(),
    };
}
