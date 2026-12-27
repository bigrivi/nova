import { startTransition, useEffect, useRef, useState } from "react";

import {
    readStoredAgentKey,
    writeStoredAgentKey,
} from "../../lib/agent-preference";
import { listAgents } from "../../lib/nova-api";
import { DEFAULT_AGENT_KEY } from "../../lib/nova-constants";
import type { NovaAgent } from "../../types/nova";

export interface AgentSelection {
    agents: NovaAgent[];
    setAgents: React.Dispatch<React.SetStateAction<NovaAgent[]>>;
    selectedAgentKey: string;
    setSelectedAgentKey: React.Dispatch<React.SetStateAction<string>>;
    selectAgent: (agentKey: string) => void;
    syncAgentForThread: (agentKey: string | null | undefined) => void;
    handleAgentsChanged: (nextAgents: NovaAgent[]) => void;
    reloadAgents: (workspaceDir?: string | null) => void;
}

/**
 * Own the agent catalog for the active workspace and the selected main-agent
 * key with localStorage persistence. The catalog refetches whenever
 * `workspaceDir` changes so project-level agents appear with builtin and user
 * ones; stale responses from a previous workspace are discarded.
 * `syncAgentForThread` adopts a thread's agent when it maps to a known main
 * agent; `handleAgentsChanged` falls back to the default when the current
 * selection disappears.
 */
export function useAgentSelection(
    workspaceDir: string | null = null,
): AgentSelection {
    const [agents, setAgents] = useState<NovaAgent[]>([]);
    const [selectedAgentKey, setSelectedAgentKey] = useState<string>(() =>
        readStoredAgentKey(),
    );
    const agentsRef = useRef<NovaAgent[]>([]);
    const requestRef = useRef(0);

    useEffect(() => {
        agentsRef.current = agents;
    }, [agents]);

    function commitAgents(nextAgents: NovaAgent[]) {
        startTransition(() => {
            setAgents(nextAgents);
            setSelectedAgentKey((current) => {
                const selectedKnown = nextAgents.some(
                    (agent) =>
                        agent.key === current && agent.kind === "main",
                );
                if (selectedKnown) {
                    return current;
                }
                writeStoredAgentKey(DEFAULT_AGENT_KEY);
                return DEFAULT_AGENT_KEY;
            });
        });
    }

    function loadAgents(targetWorkspace: string | null) {
        const requestId = ++requestRef.current;
        void listAgents(targetWorkspace).then(
            (nextAgents) => {
                if (requestRef.current !== requestId) {
                    return;
                }
                commitAgents(nextAgents);
            },
            (error) => {
                if (requestRef.current === requestId) {
                    console.error("Failed to load agents:", error);
                }
            },
        );
    }

    useEffect(() => {
        loadAgents(workspaceDir);
        return () => {
            requestRef.current += 1;
        };
        // loadAgents reads only refs and state setters; workspaceDir drives it.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [workspaceDir]);

    function selectAgent(agentKey: string) {
        setSelectedAgentKey(agentKey);
        writeStoredAgentKey(agentKey);
    }

    function syncAgentForThread(agentKey: string | null | undefined) {
        if (!agentKey) {
            return;
        }
        const known = agentsRef.current.some(
            (agent) => agent.key === agentKey && agent.kind === "main",
        );
        if (known) {
            selectAgent(agentKey);
        }
    }

    function handleAgentsChanged(nextAgents: NovaAgent[]) {
        requestRef.current += 1;
        commitAgents(nextAgents);
    }

    return {
        agents,
        setAgents,
        selectedAgentKey,
        setSelectedAgentKey,
        selectAgent,
        syncAgentForThread,
        handleAgentsChanged,
        reloadAgents: (target?: string | null) =>
            loadAgents(target === undefined ? workspaceDir : target),
    };
}
