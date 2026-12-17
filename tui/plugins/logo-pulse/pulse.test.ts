import { describe, expect, test } from "bun:test";

import {
    beginCharge,
    cellIndex,
    computeIntensities,
    createPulseState,
    hasActiveEnergy,
    isChargeComplete,
    isSolidCell,
    LOGO_COMPACT,
    LOGO_HEIGHT,
    LOGO_ROWS,
    LOGO_WIDTH,
    parseConfig,
    pruneWaves,
    releaseCharge,
    SOLID_CELLS,
} from "./pulse.ts";

const FAR_RIGHT: { x: number; y: number } = { x: 24, y: 0 };

describe("parseConfig", () => {
    test("defaults for missing or malformed options", () => {
        const expected = {
            sound: false,
            volume: 0.3,
            chargeMs: 3000,
            idle: false,
            enhanced: true,
        };
        expect(parseConfig(undefined)).toEqual(expected);
        expect(parseConfig(null)).toEqual(expected);
        expect(parseConfig("loud")).toEqual(expected);
        expect(parseConfig(42)).toEqual(expected);
    });

    test("reads known options and clamps numbers", () => {
        expect(
            parseConfig({
                sound: true,
                volume: 2,
                charge_ms: 10,
                idle: true,
                enhanced: false,
            }),
        ).toEqual({
            sound: true,
            volume: 1,
            chargeMs: 91,
            idle: true,
            enhanced: false,
        });
        expect(parseConfig({ volume: -1 }).volume).toBe(0);
        expect(parseConfig({ volume: "loud" }).volume).toBe(0.3);
        expect(parseConfig({ charge_ms: 99999 }).chargeMs).toBe(30000);
        expect(parseConfig({ charge_ms: 1234.6 }).chargeMs).toBe(1235);
        expect(parseConfig({ charge_ms: Number.NaN }).chargeMs).toBe(3000);
    });

    test("non-boolean flags fall back to defaults", () => {
        const config = parseConfig({ sound: 1, idle: "yes", enhanced: 0 });
        expect(config.sound).toBe(false);
        expect(config.idle).toBe(false);
        expect(config.enhanced).toBe(true);
    });
});

describe("logo geometry", () => {
    test("rows are 4 lines of 26 columns", () => {
        expect(LOGO_HEIGHT).toBe(4);
        expect(LOGO_WIDTH).toBe(26);
        expect(LOGO_ROWS).toHaveLength(4);
        for (const row of LOGO_ROWS) expect(Array.from(row)).toHaveLength(26);
        expect(LOGO_COMPACT).toBe("N O V A");
    });

    test("solid cells match the block letters", () => {
        expect(SOLID_CELLS).toHaveLength(40);
        expect(isSolidCell(0, 0)).toBe(true);
        expect(isSolidCell(1, 0)).toBe(false);
        expect(isSolidCell(FAR_RIGHT.x, FAR_RIGHT.y)).toBe(true);
        expect(isSolidCell(25, 0)).toBe(false);
    });
});

describe("resting state", () => {
    test("all intensities are zero and no timer energy is reported", () => {
        const config = parseConfig(undefined);
        const state = createPulseState();
        const intensities = computeIntensities(state, 5000, config);
        expect(intensities).toHaveLength(LOGO_WIDTH * LOGO_HEIGHT);
        expect(intensities.every((value) => value === 0)).toBe(true);
        expect(hasActiveEnergy(state, 5000, config)).toBe(false);
    });
});

describe("charge", () => {
    test("press is ignored before the 90ms anti-accidental delay", () => {
        const config = parseConfig(undefined);
        const state = beginCharge(createPulseState(), { x: 0, y: 0 }, 1000);
        const early = computeIntensities(state, 1089, config);
        expect(early[cellIndex(0, 0)]).toBe(0);
        const released = releaseCharge(state, 1050, config.chargeMs);
        expect(released.released).toBe(false);
        expect(released.state.charge).toBeNull();
        expect(released.state.waves).toHaveLength(0);
    });

    test("held cell and its neighbourhood light up, far cells stay dark", () => {
        const config = parseConfig(undefined);
        const state = beginCharge(createPulseState(), { x: 0, y: 0 }, 1000);
        const intensities = computeIntensities(state, 2000, config);
        const held = intensities[cellIndex(0, 0)] ?? 0;
        const far = intensities[cellIndex(FAR_RIGHT.x, FAR_RIGHT.y)] ?? 0;
        expect(held).toBeGreaterThan(0.2);
        expect(held).toBeGreaterThan(far);
        expect(far).toBeLessThan(0.01);
        // neighbouring non-solid cells never take energy
        expect(intensities[cellIndex(1, 0)]).toBe(0);
        expect(hasActiveEnergy(state, 2000, config)).toBe(true);
    });

    test("full hold reports completion exactly at charge_ms", () => {
        const state = beginCharge(createPulseState(), { x: 0, y: 0 }, 1000);
        expect(isChargeComplete(state, 3999, 3000)).toBe(false);
        expect(isChargeComplete(state, 4000, 3000)).toBe(true);
    });

    test("burst release fires once and is stronger than a manual release", () => {
        const config = parseConfig(undefined);
        const manual = releaseCharge(
            beginCharge(createPulseState(), { x: 0, y: 0 }, 0),
            3000,
            config.chargeMs,
        );
        const burst = releaseCharge(
            beginCharge(createPulseState(), { x: 0, y: 0 }, 0),
            3000,
            config.chargeMs,
            { burst: true },
        );
        expect(manual.released).toBe(true);
        expect(burst.released).toBe(true);
        expect(burst.state.waves[0]?.strength ?? 0).toBeGreaterThan(
            manual.state.waves[0]?.strength ?? 0,
        );
        // charge is cleared, so a later mouse-up cannot re-fire it
        expect(releaseCharge(burst.state, 3100, config.chargeMs).released).toBe(
            false,
        );
    });
});

describe("release wave", () => {
    function releasedState() {
        const config = parseConfig(undefined);
        const result = releaseCharge(
            beginCharge(createPulseState(), { x: 0, y: 0 }, 10000),
            11000,
            config.chargeMs,
        );
        return { config, state: result.state };
    }

    test("wave starts at the release point and reaches far cells later", () => {
        const { config, state } = releasedState();
        const atRelease = computeIntensities(state, 11000, config);
        expect(atRelease[cellIndex(0, 0)] ?? 0).toBeGreaterThan(0.5);
        expect(atRelease[cellIndex(FAR_RIGHT.x, FAR_RIGHT.y)] ?? 0).toBeLessThan(
            0.01,
        );

        // 24 cells at 30 cells/s => the front arrives ~800ms after release
        const atArrival = computeIntensities(state, 11800, config);
        const far = atArrival[cellIndex(FAR_RIGHT.x, FAR_RIGHT.y)] ?? 0;
        expect(far).toBeGreaterThan(0.2);
        expect(far).toBeGreaterThan(
            atRelease[cellIndex(FAR_RIGHT.x, FAR_RIGHT.y)] ?? 0,
        );
    });

    test("afterglow decays and dies out after ~1600ms", () => {
        const { config, state } = releasedState();
        const shortlyAfter = computeIntensities(state, 12600, config);
        const longAfter = computeIntensities(state, 13500, config);
        const index = cellIndex(FAR_RIGHT.x, FAR_RIGHT.y);
        expect(shortlyAfter[index] ?? 0).toBeGreaterThan(0.05);
        expect(longAfter[index] ?? 0).toBeLessThan(0.05);
        expect(hasActiveEnergy(state, 12600, config)).toBe(true);
        expect(hasActiveEnergy(state, 14000, config)).toBe(false);
        expect(pruneWaves(state, 14000).waves).toHaveLength(0);
    });
});

describe("combo", () => {
    test("rapid releases stack levels 1 to 3, then the window resets", () => {
        const config = parseConfig(undefined);
        const press = (
            state: ReturnType<typeof createPulseState>,
            start: number,
        ) => releaseCharge(beginCharge(state, { x: 0, y: 0 }, start), start + 200, config.chargeMs);

        let state = createPulseState();
        const levels: number[] = [];
        for (const start of [0, 400, 800, 1200]) {
            const result = press(state, start);
            expect(result.released).toBe(true);
            levels.push(result.comboLevel);
            state = result.state;
        }
        expect(levels).toEqual([1, 2, 3, 3]);

        // later releases are stronger and faster than the first
        const first = state.waves[0];
        const third = state.waves[2];
        expect(third?.strength ?? 0).toBeGreaterThan(first?.strength ?? 0);
        expect(third?.speedCellsPerMs ?? 0).toBeGreaterThan(
            first?.speedCellsPerMs ?? 0,
        );

        const afterWindow = press(state, 3000);
        expect(afterWindow.comboLevel).toBe(1);
    });
});

describe("idle shimmer", () => {
    test("sweeps the mark only when enabled", () => {
        const state = createPulseState();
        const off = parseConfig(undefined);
        const on = parseConfig({ idle: true });
        const index = cellIndex(10, 0);
        expect(computeIntensities(state, 1895, off)[index]).toBe(0);
        expect(computeIntensities(state, 1895, on)[index] ?? 0).toBeGreaterThan(
            0.15,
        );
        expect(computeIntensities(state, 0, on)[index] ?? 0).toBeLessThan(
            0.01,
        );
        expect(hasActiveEnergy(state, 0, on)).toBe(true);
        expect(hasActiveEnergy(state, 0, off)).toBe(false);
    });
});
