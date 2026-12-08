import { describe, expect, test } from "bun:test";
import { createElement } from "react";
import { loadList, useListScreen } from "./use-list-screen.ts";

const { testRender } = await import("@opentui/react/test-utils");
const { act } = await import("react");

describe("loadList", () => {
    test("returns the loader's items", async () => {
        expect(await loadList(async () => [1, 2, 3])).toEqual({
            items: [1, 2, 3],
            error: "",
        });
    });

    test("captures an Error message", async () => {
        expect(
            await loadList(async () => {
                throw new Error("boom");
            }),
        ).toEqual({ items: [], error: "boom" });
    });

    test("captures a non-Error rejection", async () => {
        expect(
            await loadList(async () => {
                throw "nope";
            }),
        ).toEqual({ items: [], error: "nope" });
    });
});

describe("removeWhere", () => {
    test("drops matching rows locally", async () => {
        let remove!: (predicate: (item: number) => boolean) => void;
        let items: number[] = [];
        function Probe() {
            const screen = useListScreen(async () => [1, 2, 3]);
            remove = screen.removeWhere;
            items = screen.items;
            return null;
        }
        const setup = await testRender(createElement(Probe), {
            width: 40,
            height: 10,
        });
        for (let pass = 0; pass < 10 && items.length === 0; pass += 1) {
            await setup.flush();
            await new Promise((resolve) => setTimeout(resolve, 10));
        }
        expect(items).toEqual([1, 2, 3]);
        await act(async () => {
            remove((item) => item === 2);
        });
        await setup.flush();
        expect(items).toEqual([1, 3]);
    });
});
