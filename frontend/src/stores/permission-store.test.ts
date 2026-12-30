import { beforeEach, describe, expect, it } from "vitest";

import {
    normalizeMode,
    usePermissionStore,
} from "./permission-store";

beforeEach(() => {
    usePermissionStore.setState({ mode: "ask", hydrated: false });
});

describe("normalizeMode", () => {
    it("passes the three valid modes through", () => {
        expect(normalizeMode("ask")).toBe("ask");
        expect(normalizeMode("acceptEdits")).toBe("acceptEdits");
        expect(normalizeMode("dontAsk")).toBe("dontAsk");
    });

    it("falls back to ask for invalid, null, and undefined values", () => {
        expect(normalizeMode("bogus")).toBe("ask");
        expect(normalizeMode("")).toBe("ask");
        expect(normalizeMode("ASK")).toBe("ask");
        expect(normalizeMode(null)).toBe("ask");
        expect(normalizeMode(undefined)).toBe("ask");
    });
});

describe("usePermissionStore", () => {
    it("setMode updates the mode", () => {
        usePermissionStore.getState().setMode("acceptEdits");
        expect(usePermissionStore.getState().mode).toBe("acceptEdits");
        usePermissionStore.getState().setMode("dontAsk");
        expect(usePermissionStore.getState().mode).toBe("dontAsk");
    });

    it("seeds once from the server mode", () => {
        usePermissionStore.getState().seedMode("dontAsk");
        expect(usePermissionStore.getState().mode).toBe("dontAsk");
        expect(usePermissionStore.getState().hydrated).toBe(true);

        usePermissionStore.getState().seedMode("ask");
        expect(usePermissionStore.getState().mode).toBe("dontAsk");
    });

    it("does not let a late seed override a user choice", () => {
        usePermissionStore.getState().setMode("acceptEdits");
        usePermissionStore.getState().seedMode("dontAsk");
        expect(usePermissionStore.getState().mode).toBe("acceptEdits");
    });

    it("normalizes an invalid seed to ask", () => {
        usePermissionStore.getState().seedMode("nope");
        expect(usePermissionStore.getState().mode).toBe("ask");
    });
});
