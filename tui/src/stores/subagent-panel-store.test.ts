import { beforeEach, describe, expect, test } from "bun:test";
import type { NovaTask } from "../api/types.ts";
import { useSubagentPanelStore } from "./subagent-panel-store.ts";

function task(id: string): NovaTask {
    return {
        task_id: id,
        kind: "subagent",
        session_id: "s1",
        label: id,
        status: "running",
        background: true,
        created_at_ms: 0,
        started_at_ms: 0,
        finished_at_ms: null,
        timeout_seconds: null,
        exit_code: null,
        output_bytes: 0,
        output_truncated: false,
        result: "",
        error: null,
        progress: null,
        progress_message: null,
        last_activity_at_ms: null,
        metadata: {},
    };
}

beforeEach(() => {
    useSubagentPanelStore.setState({
        open: false,
        selected: 0,
        activeOnly: true,
        entries: [],
    });
});

describe("subagent panel store", () => {
    test("down wraps around the end of the list", () => {
        const panel = useSubagentPanelStore.getState();
        panel.setEntries([task("a"), task("b")]);
        panel.openPanel();
        panel.setSelected(1);
        useSubagentPanelStore.getState().move(1);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
        expect(useSubagentPanelStore.getState().open).toBe(true);
    });

    test("up on the first row closes the panel", () => {
        const panel = useSubagentPanelStore.getState();
        panel.setEntries([task("a"), task("b")]);
        panel.openPanel();
        panel.setSelected(0);
        useSubagentPanelStore.getState().move(-1);
        expect(useSubagentPanelStore.getState().open).toBe(false);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
    });

    test("up elsewhere steps back without closing", () => {
        const panel = useSubagentPanelStore.getState();
        panel.setEntries([task("a"), task("b")]);
        panel.openPanel();
        panel.setSelected(1);
        useSubagentPanelStore.getState().move(-1);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
        expect(useSubagentPanelStore.getState().open).toBe(true);
    });

    test("moving with no entries does nothing", () => {
        useSubagentPanelStore.getState().openPanel();
        useSubagentPanelStore.getState().move(1);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
        expect(useSubagentPanelStore.getState().open).toBe(true);
        useSubagentPanelStore.getState().move(-1);
        expect(useSubagentPanelStore.getState().open).toBe(true);
    });

    test("toggling the filter resets the selection", () => {
        const panel = useSubagentPanelStore.getState();
        panel.setEntries([task("a"), task("b"), task("c")]);
        panel.setSelected(2);
        useSubagentPanelStore.getState().toggleFilter();
        expect(useSubagentPanelStore.getState().activeOnly).toBe(false);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
    });

    test("setEntries clamps the selection into the list", () => {
        const panel = useSubagentPanelStore.getState();
        panel.setEntries([task("a"), task("b"), task("c")]);
        panel.setSelected(2);
        useSubagentPanelStore.getState().setEntries([task("a")]);
        expect(useSubagentPanelStore.getState().selected).toBe(0);
    });
});
