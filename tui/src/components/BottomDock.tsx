/** The bottom of the app: a question card, an approval dialog, or the composer.
 *
 *  The composer lives in one wrapper box for both layouts, so switching
 *  between the launch card and the plain bar only changes props: the draft
 *  inside the composer survives the switch.
 */
import { useTheme } from "../context/theme.tsx";
import { exitSubagentView } from "../lib/subagent-nav.ts";
import { renderPanelSlots } from "../plugins/registry.ts";
import { useApprovalStore } from "../stores/approval-store.ts";
import { useAskUserStore } from "../stores/ask-user-store.ts";
import { useChatStore } from "../stores/chat-store.ts";
import { useScreenStore } from "../stores/screen-store.ts";
import { useTabStore } from "../stores/tab-store.ts";
import { submitAskAnswers, submitAskCancel } from "../stream/chat-stream.ts";
import { ApprovalDialog } from "./ApprovalDialog.tsx";
import { AskUserCard } from "./AskUserCard.tsx";
import { Composer, type ComposerCommandHandler } from "./Composer.tsx";
import { LaunchFrame } from "./screens/LaunchFrame.tsx";
import { LaunchScreen } from "./screens/LaunchScreen.tsx";
import { hintAt } from "./screens/launch.ts";

type BottomDockProps = {
    launching: boolean;
    hintIndex: number;
    hints: string[];
    animate: boolean;
    onCommand: ComposerCommandHandler;
};

function NoModelNotice() {
    const theme = useTheme();
    return (
        <box
            marginTop={1}
            onMouseUp={() =>
                useScreenStore
                    .getState()
                    .open({ kind: "connect-provider" })
            }
        >
            <text
                fg={theme.feedback.running}
                content="No model selected — /connect to add a provider (click to open)"
            />
        </box>
    );
}

export function BottomDock({
    launching,
    hintIndex,
    hints,
    animate,
    onCommand,
}: BottomDockProps) {
    const theme = useTheme();
    const askQuestions = useAskUserStore((state) => state.active);
    const askTabId = useAskUserStore((state) => state.activeTabId);
    const approval = useApprovalStore((state) => state.pending);
    const needsModel = useChatStore((state) => !state.provider || !state.model);
    const screenOpen = useScreenStore((state) => state.current !== null);
    // The dialog belongs to the tab that raised it. Showing it on another tab
    // asked the user to answer a question about a transcript they cannot see.
    const activeTabId = useTabStore((state) => state.activeId);
    const activeSessionId = useChatStore((state) => state.sessionId);
    // A question with no tab is the shell's own (a headless turn), so it is
    // shown wherever the user happens to be.
    const askMine =
        askQuestions !== null && (askTabId === null || askTabId === activeTabId);
    const approvalMine =
        approval !== null && approval.sessionId === activeSessionId;
    // A subagent view is read-only here: the breadcrumb replaces the composer
    // and Escape (or a click) climbs back to the parent session.
    const viewDepth = useTabStore(
        (state) =>
            state.tabs.find((tab) => tab.id === state.activeId)?.viewStack
                .length ?? 0,
    );
    const agentName = useChatStore((state) => state.agentName);

    if (askMine) {
        return (
            <AskUserCard
                questions={askQuestions}
                onSubmit={(answers) => {
                    void submitAskAnswers(askQuestions, answers);
                }}
                onCancel={() => submitAskCancel(askQuestions)}
            />
        );
    }
    if (approvalMine) {
        return <ApprovalDialog pending={approval} />;
    }
    if (viewDepth > 0) {
        const exit = (): void => {
            void exitSubagentView();
        };
        return (
            <box
                flexDirection="row"
                justifyContent="space-between"
                paddingX={2}
                height={1}
                flexShrink={0}
                border={["top", "bottom"]}
                borderStyle="single"
                borderColor={theme.text.muted}
            >
                <box
                    flexDirection="row"
                    flexShrink={1}
                    minWidth={0}
                    onMouseUp={exit}
                >
                    <text fg={theme.feedback.running} content="↳ " />
                    <text
                        fg={theme.text.base}
                        wrapMode="none"
                        truncate
                        content={`viewing ${agentName || "subagent"} · esc to parent`}
                    />
                </box>
                <box flexShrink={0} onMouseUp={exit}>
                    <text fg={theme.text.muted} content="back" />
                </box>
            </box>
        );
    }
    // A modal screen from the launch screen covers the whole terminal; leaving
    // the launch card behind it only showed its border beside the panel.
    if (launching && screenOpen) {
        return null;
    }
    return (
        <box
            flexDirection="column"
            flexGrow={launching ? 1 : 0}
            flexShrink={0}
            justifyContent={launching ? "center" : "flex-start"}
            alignItems={launching ? "center" : "stretch"}
        >
            {launching ? <LaunchScreen /> : null}
            {renderPanelSlots("composer-above", {
                theme,
                sessionId: activeSessionId,
            })}
            <LaunchFrame active={launching}>
                <Composer
                    onCommand={onCommand}
                    variant={launching ? "card" : "bar"}
                    placeholder={
                        launching
                            ? animate
                                ? hintAt(hintIndex, hints)
                                : hints[0]
                            : undefined
                    }
                />
            </LaunchFrame>
            {launching && needsModel ? <NoModelNotice /> : null}
        </box>
    );
}
