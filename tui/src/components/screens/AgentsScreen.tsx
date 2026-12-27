/** Agents screen: browse and switch the active main agent (Enter on an agent
 *  in delete mode removes it). */
import { deleteAgent, listAgents } from "../../api/nova-api.ts";
import { useChatStore } from "../../stores/chat-store.ts";
import { useScreenStore } from "../../stores/screen-store.ts";
import { useToastStore } from "../../stores/toast-store.ts";
import { WORKSPACE_DIR } from "../../workspace.ts";
import { SearchableList } from "./SearchableList.tsx";
import { ScreenLoading } from "./ScreenLoading.tsx";
import { useListScreen } from "./use-list-screen.ts";

export function AgentsScreen({ deletable }: { deletable: boolean }) {
    const currentAgentKey = useChatStore((state) => state.agentKey);
    const { items: agents, ready, error, defaultValue, reload } =
        useListScreen(
            async () =>
                (await listAgents(WORKSPACE_DIR)).filter(
                    (agent) => agent.kind !== "sub",
                ),
            (items) =>
                items.find((agent) => agent.key === currentAgentKey)?.key,
        );

    async function handleSelect(value: string): Promise<void> {
        const agent = agents.find((record) => record.key === value);
        if (!agent) return;
        if (!deletable) {
            const chat = useChatStore.getState();
            chat.setAgent(agent.key, agent.name);
            if (agent.provider && agent.model) {
                chat.setRoute({ provider: agent.provider, model: agent.model });
            }
            useScreenStore.getState().close();
            return;
        }
        if (agent.key === "main") {
            useToastStore.getState().show("Cannot delete the main agent");
            return;
        }
        // Legacy records without a source predate project agents; only a
        // known non-user source is read-only.
        if (agent.source != null && agent.source !== "user") {
            useToastStore.getState().show("Cannot delete read-only agent");
            return;
        }
        try {
            await deleteAgent(agent.key);
            reload();
        } catch (err) {
            useToastStore
                .getState()
                .show(err instanceof Error ? err.message : String(err));
        }
    }

    if (!ready) {
        return <ScreenLoading message={error || "Loading agents..."} />;
    }

    return (
        <SearchableList
            title={deletable ? "Delete Agent (select to delete)" : "Agents"}
            items={agents.map((agent) => ({
                label: `${agent.key}  —  ${agent.name}${
                    agent.source != null && agent.source !== "user"
                        ? ` [${agent.source}]`
                        : ""
                }`,
                value: agent.key,
            }))}
            onSelect={(value) => void handleSelect(value)}
            onClose={() => useScreenStore.getState().close()}
            emptyText={error || "no agents"}
            defaultValue={defaultValue}
        />
    );
}
