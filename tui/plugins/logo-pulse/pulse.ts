/** Pure pulse model for the Nova logo mark: config, geometry, energy field.
 *
 *  No React / OpenTUI imports: the host component maps the per-cell
 *  intensities computed here onto theme colours. Times are milliseconds
 *  (any monotonic clock; `Date.now()` in the component).
 */

/** Minimum hold before a press counts as a charge (anti-accidental). */
export const PRESS_DELAY_MS = 90;
/** Combo window: releases within this of the previous stack a level. */
export const COMBO_WINDOW_MS = 1500;
/** How long a cell keeps glowing after the wavefront passes it. */
export const AFTERGLOW_MS = 1600;
/** Idle shimmer period (only used when `idle` is enabled). */
export const IDLE_PERIOD_MS = 4600;
/** Expanding wave speed, cells per second, before combo multipliers. */
export const WAVE_SPEED_CELLS_PER_SEC = 30;

/** Below this terminal height the mark is dropped to save room. */
export const LOGO_MIN_HEIGHT = 14;
/** Below this terminal width the full mark gives way to one line. */
export const LOGO_COMPACT_WIDTH = 56;

const N = ["█   █", "██  █", "█ █ █", "█  ██"];
const O = [" ███ ", "█   █", "█   █", " ███ "];
const V = ["█   █", "█   █", " █ █ ", "  █  "];
const A = [" ███ ", "█   █", "█████", "█   █"];

/** Full mark rows, letters joined with a two-column gap (26 wide, 4 tall). */
export const LOGO_ROWS: readonly string[] = N.map((_, row) =>
    [N, O, V, A].map((letter) => letter[row]).join("  "),
);

/** Single-line fallback for narrow terminals. */
export const LOGO_COMPACT = "N O V A";

export const LOGO_WIDTH = 26;
export const LOGO_HEIGHT = 4;

/** A cell coordinate in logo space: `x` 0..25 left→right, `y` 0..3 top→bottom. */
export type LogoPoint = { x: number; y: number };

/** Flat index into a `LOGO_WIDTH * LOGO_HEIGHT` intensity array. */
export function cellIndex(x: number, y: number): number {
    return y * LOGO_WIDTH + x;
}

/** Every solid (non-space) cell of the mark, row by row. */
export const SOLID_CELLS: readonly LogoPoint[] = LOGO_ROWS.flatMap(
    (line, y) =>
        Array.from(line).flatMap((char, x) =>
            char === " " ? [] : [{ x, y }],
        ),
);

const SOLID_SET = new Set(SOLID_CELLS.map((cell) => cellIndex(cell.x, cell.y)));

/** True when `(x, y)` is a solid logo cell that can be pressed. */
export function isSolidCell(x: number, y: number): boolean {
    return SOLID_SET.has(cellIndex(x, y));
}

function distance(a: LogoPoint, b: LogoPoint): number {
    return Math.hypot(a.x - b.x, a.y - b.y);
}

/** Resolved plugin options. */
export type PulseConfig = {
    sound: boolean;
    volume: number;
    chargeMs: number;
    idle: boolean;
    enhanced: boolean;
};

export const DEFAULT_PULSE_CONFIG: PulseConfig = {
    sound: false,
    volume: 0.3,
    chargeMs: 3000,
    idle: false,
    enhanced: true,
};

function asRecord(value: unknown): Record<string, unknown> | null {
    return typeof value === "object" && value !== null
        ? (value as Record<string, unknown>)
        : null;
}

function boolOption(
    record: Record<string, unknown>,
    key: string,
    fallback: boolean,
): boolean {
    const value = record[key];
    return typeof value === "boolean" ? value : fallback;
}

function volumeOption(record: Record<string, unknown>): number {
    const value = record["volume"];
    if (typeof value !== "number" || !Number.isFinite(value)) {
        return DEFAULT_PULSE_CONFIG.volume;
    }
    return Math.min(1, Math.max(0, value));
}

function chargeMsOption(record: Record<string, unknown>): number {
    const value = record["charge_ms"] ?? record["chargeMs"];
    if (typeof value !== "number" || !Number.isFinite(value)) {
        return DEFAULT_PULSE_CONFIG.chargeMs;
    }
    return Math.min(30000, Math.max(91, Math.round(value)));
}

/** Parse host plugin options into a clamped config; never throws. */
export function parseConfig(options: unknown): PulseConfig {
    const record = asRecord(options);
    if (record === null) return { ...DEFAULT_PULSE_CONFIG };
    return {
        sound: boolOption(record, "sound", DEFAULT_PULSE_CONFIG.sound),
        volume: volumeOption(record),
        chargeMs: chargeMsOption(record),
        idle: boolOption(record, "idle", DEFAULT_PULSE_CONFIG.idle),
        enhanced: boolOption(
            record,
            "enhanced",
            DEFAULT_PULSE_CONFIG.enhanced,
        ),
    };
}

/** An in-progress press on a solid cell. */
export type Charge = {
    point: LogoPoint;
    startedAt: number;
    /** Set once the full-hold burst has fired for this press. */
    bursted: boolean;
};

/** One released pulse wave expanding from its release point. */
export type Wave = {
    point: LogoPoint;
    releasedAt: number;
    /** Peak intensity scaling (hold length × combo, burst bonus included). */
    strength: number;
    /** Wavefront speed in cells per millisecond. */
    speedCellsPerMs: number;
    /** 1..3, stacked by rapid successive releases. */
    comboLevel: number;
};

/** Mutable-by-replacement pulse state (every transition returns a copy). */
export type PulseState = {
    charge: Charge | null;
    waves: readonly Wave[];
    /** Combo level of the most recent release, 0 before the first. */
    comboLevel: number;
    lastReleaseAt: number | null;
};

export function createPulseState(): PulseState {
    return { charge: null, waves: [], comboLevel: 0, lastReleaseAt: null };
}

/** Begin (or restart) a press at a solid cell. */
export function beginCharge(
    state: PulseState,
    point: LogoPoint,
    now: number,
): PulseState {
    return {
        ...state,
        charge: { point, startedAt: now, bursted: false },
    };
}

/** Hold progress 0..1 for the current charge; 0 when not charging. */
export function chargeProgress(
    state: PulseState,
    now: number,
    chargeMs: number,
): number {
    if (state.charge === null) return 0;
    const held = now - state.charge.startedAt;
    if (held < PRESS_DELAY_MS) return 0;
    return Math.min(1, held / chargeMs);
}

/** True once the current press has crossed the anti-accidental delay. */
export function isChargeActive(state: PulseState, now: number): boolean {
    return (
        state.charge !== null && now - state.charge.startedAt >= PRESS_DELAY_MS
    );
}

/** True when the current press has held long enough to burst. */
export function isChargeComplete(
    state: PulseState,
    now: number,
    chargeMs: number,
): boolean {
    return (
        state.charge !== null &&
        !state.charge.bursted &&
        now - state.charge.startedAt >= chargeMs
    );
}

/**
 * Release the current press as a wave. Presses shorter than
 * {@link PRESS_DELAY_MS} are dropped (no wave, combo untouched).
 * Returns the next state and whether a wave was actually released.
 */
export function releaseCharge(
    state: PulseState,
    now: number,
    chargeMs: number,
    options?: { burst?: boolean },
): { state: PulseState; released: boolean; comboLevel: number } {
    const charge = state.charge;
    if (charge === null) return { state, released: false, comboLevel: 0 };
    const held = now - charge.startedAt;
    const cleared: PulseState = { ...state, charge: null };
    if (held < PRESS_DELAY_MS) {
        return { state: cleared, released: false, comboLevel: 0 };
    }
    const withinCombo =
        state.lastReleaseAt !== null &&
        now - state.lastReleaseAt <= COMBO_WINDOW_MS;
    const comboLevel = withinCombo
        ? Math.min(3, state.comboLevel + 1)
        : 1;
    const progress = Math.min(1, held / chargeMs);
    const burstBonus = options?.burst === true ? 1.35 : 1;
    const strength =
        (0.5 + 0.5 * progress) * (1 + (comboLevel - 1) * 0.3) * burstBonus;
    const wave: Wave = {
        point: charge.point,
        releasedAt: now,
        strength,
        speedCellsPerMs:
            (WAVE_SPEED_CELLS_PER_SEC / 1000) *
            (1 + (comboLevel - 1) * 0.25),
        comboLevel,
    };
    return {
        state: {
            ...cleared,
            waves: [...state.waves, wave],
            comboLevel,
            lastReleaseAt: now,
        },
        released: true,
        comboLevel,
    };
}

/** Drop waves whose afterglow has fully decayed for every cell. */
export function pruneWaves(state: PulseState, now: number): PulseState {
    const maxDistance = Math.hypot(LOGO_WIDTH, LOGO_HEIGHT);
    const waves = state.waves.filter((wave) => {
        const age = now - wave.releasedAt;
        const lastArrival = maxDistance / wave.speedCellsPerMs;
        return age >= 0 && age - lastArrival <= AFTERGLOW_MS;
    });
    return waves.length === state.waves.length ? state : { ...state, waves };
}

function chargeIntensity(
    state: PulseState,
    now: number,
    chargeMs: number,
    x: number,
    y: number,
): number {
    const charge = state.charge;
    if (charge === null) return 0;
    const held = now - charge.startedAt;
    if (held < PRESS_DELAY_MS) return 0;
    const progress = Math.min(1, held / chargeMs);
    const d = distance(charge.point, { x, y });
    const sigma = 1.1 + progress * 3.0;
    const amplitude = 0.3 + 0.7 * progress;
    return amplitude * Math.exp(-(d * d) / (2 * sigma * sigma));
}

function waveIntensity(
    wave: Wave,
    now: number,
    x: number,
    y: number,
): number {
    const age = now - wave.releasedAt;
    if (age < 0) return 0;
    const d = distance(wave.point, { x, y });
    const radius = wave.speedCellsPerMs * age;
    const sigma = 2.2;
    const front =
        wave.strength *
        Math.exp(-age / 950) *
        Math.exp(-((d - radius) ** 2) / (2 * sigma * sigma));
    const arrival = d / wave.speedCellsPerMs;
    const afterglowAge = age - arrival;
    const afterglow =
        afterglowAge >= 0 && afterglowAge <= AFTERGLOW_MS
            ? wave.strength * 0.55 * Math.exp(-afterglowAge / 520)
            : 0;
    return front + afterglow;
}

function idleIntensity(now: number, x: number, y: number): number {
    const phase = (now % IDLE_PERIOD_MS) / IDLE_PERIOD_MS;
    const center = -4 + phase * (LOGO_WIDTH + 8);
    const position = x + y * 0.6;
    return 0.18 * Math.exp(-((position - center) ** 2) / (2 * 3 * 3));
}

/**
 * Per-cell energy (0 = resting, ~1 = peak) for every logo cell,
 * row-major, length `LOGO_WIDTH * LOGO_HEIGHT`. Non-solid cells are 0.
 * Resting state with no charge, no waves and `idle: false` is all zeros.
 */
export function computeIntensities(
    state: PulseState,
    now: number,
    config: PulseConfig,
): readonly number[] {
    const intensities = new Array<number>(LOGO_WIDTH * LOGO_HEIGHT).fill(0);
    for (let y = 0; y < LOGO_HEIGHT; y += 1) {
        for (let x = 0; x < LOGO_WIDTH; x += 1) {
            if (!isSolidCell(x, y)) continue;
            let value = chargeIntensity(state, now, config.chargeMs, x, y);
            for (const wave of state.waves) {
                value = Math.max(value, waveIntensity(wave, now, x, y));
            }
            if (config.idle) {
                value = Math.max(value, idleIntensity(now, x, y));
            }
            intensities[cellIndex(x, y)] = Math.min(1, Math.max(0, value));
        }
    }
    return intensities;
}

/**
 * True while the component must keep a frame timer running: an active
 * charge, a live wave, or idle shimmer. A resting logo runs no timers.
 */
export function hasActiveEnergy(
    state: PulseState,
    now: number,
    config: PulseConfig,
): boolean {
    if (config.idle) return true;
    if (isChargeActive(state, now)) return true;
    const pruned = pruneWaves(state, now);
    return pruned.waves.length > 0;
}
