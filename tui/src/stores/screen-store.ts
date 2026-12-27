/** Screen navigation state: currently open modal screen (zustand) */
import { create } from "zustand";

export type Screen =
    | { kind: "sessions" }
    | { kind: "help" }
    | { kind: "models" }
    | { kind: "connect-provider" }
    | { kind: "theme" }
    | { kind: "variants" }
    | { kind: "agents" }
    | { kind: "create-agent" }
    | { kind: "delete-agent" }
    | { kind: "permissions" }
    | { kind: "rewind" }
    | { kind: "edit" }
    | { kind: "message-actions"; messageId: string; text: string }
    | { kind: "queued-actions"; queueId: string }
    | { kind: "copy-code-block"; blocks: string[] }
    | { kind: "copy-code-block"; blocks: string[] }
    | { kind: "stats" }
    | { kind: "tasks" }
    | { kind: "mcp" }
    | { kind: "memory" }
    | { kind: "diff" }
    | { kind: "commit" }
    | { kind: "review" }
    | { kind: "pr-comments" }
    | { kind: "btw"; question: string };

type ScreenState = {
    current: Screen | null;
    open: (screen: Screen) => void;
    close: () => void;
};

export const useScreenStore = create<ScreenState>((set) => ({
    current: null,
    open: (screen) => set({ current: screen }),
    close: () => set({ current: null }),
}));
