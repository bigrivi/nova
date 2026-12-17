/** Nova TUI logo-pulse plugin: press-and-hold the wordmark to charge it,
 *  release to send a wave through the letters.
 *
 *  Resting, this renders exactly like the stock NovaLogo (muted glyphs with
 *  a tinted shadow cell behind each block). No timer runs while resting
 *  unless the `idle` option enables the slow shimmer.
 */
import { TextAttributes, CliRenderEvents, type BoxRenderable } from "@opentui/core";
import { useRenderer, useTerminalDimensions } from "@opentui/react";
import { useEffect, useRef, useState } from "react";

import type { TuiPlugin } from "../../src/plugins/types.ts";
import type { Theme } from "../../src/themes/types.ts";
import {
    beginCharge,
    computeIntensities,
    createPulseState,
    isChargeComplete,
    isSolidCell,
    LOGO_COMPACT,
    LOGO_COMPACT_WIDTH,
    LOGO_HEIGHT,
    LOGO_MIN_HEIGHT,
    LOGO_ROWS,
    LOGO_WIDTH,
    parseConfig,
    pruneWaves,
    releaseCharge,
    type PulseConfig,
    type PulseState,
} from "./pulse.ts";
import { createSfx, type SfxHandle } from "./sfx.ts";

/** Linear mix of two `#rrggbb` colours; `amount` 0 keeps *from*, 1 returns *to*. */
function mixColor(from: string, to: string, amount: number): string {
    const channels = (hex: string): [number, number, number] =>
        [1, 3, 5].map((offset) =>
            parseInt(hex.slice(offset, offset + 2), 16),
        ) as [number, number, number];
    const [r1, g1, b1] = channels(from);
    const [r2, g2, b2] = channels(to);
    const mix = (a: number, b: number) => Math.round(a + (b - a) * amount);
    return `#${[mix(r1, r2), mix(g1, g2), mix(b1, b2)]
        .map((value) => value.toString(16).padStart(2, "0"))
        .join("")}`;
}

/** Colour along `stops` (evenly spaced when more than two are given by array order). */
function gradientColor(stops: readonly string[], t: number): string {
    const clamped = Math.min(1, Math.max(0, t));
    const scaled = clamped * (stops.length - 1);
    const index = Math.min(stops.length - 2, Math.floor(scaled));
    const from = stops[index] ?? stops[0] ?? "#ffffff";
    const to = stops[index + 1] ?? from;
    return mixColor(from, to, scaled - index);
}

type LogoPulseProps = {
    theme: Theme;
    config: PulseConfig;
    sfx: SfxHandle;
};

function LogoPulse({ theme, config, sfx }: LogoPulseProps) {
    const dims = useTerminalDimensions();
    const renderer = useRenderer();
    const boxRef = useRef<BoxRenderable>(null);
    const stateRef = useRef<PulseState>(createPulseState());
    const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
    const [pulseState, setPulseState] = useState<PulseState>(stateRef.current);
    const [now, setNow] = useState(() => Date.now());

    const mode =
        dims.height < LOGO_MIN_HEIGHT
            ? "hidden"
            : dims.width < LOGO_COMPACT_WIDTH
              ? "compact"
              : "full";
    const modeRef = useRef(mode);
    modeRef.current = mode;

    const stopTimer = (): void => {
        if (timerRef.current !== null) {
            clearInterval(timerRef.current);
            timerRef.current = null;
        }
    };

    const tick = (): void => {
        const t = Date.now();
        let state = stateRef.current;
        if (isChargeComplete(state, t, config.chargeMs)) {
            const result = releaseCharge(state, t, config.chargeMs, {
                burst: true,
            });
            state = result.state;
            sfx.chargeStop();
            if (result.released) sfx.pulse(result.comboLevel);
        }
        state = pruneWaves(state, t);
        stateRef.current = state;
        setPulseState(state);
        setNow(t);
        // Keep ticking for a pending press too: it crosses the
        // anti-accidental delay (and may burst) on a later tick.
        const pending = state.charge !== null;
        if (!config.idle && !pending && state.waves.length === 0) {
            stopTimer();
        }
    };
    const tickRef = useRef(tick);
    tickRef.current = tick;

    const startTimer = (): void => {
        if (timerRef.current !== null) return;
        timerRef.current = setInterval(() => tickRef.current(), 40);
    };

    const publish = (): void => {
        setPulseState(stateRef.current);
        setNow(Date.now());
    };

    const releaseNow = (): void => {
        if (stateRef.current.charge === null) return;
        const result = releaseCharge(stateRef.current, Date.now(), config.chargeMs);
        stateRef.current = result.state;
        sfx.chargeStop();
        if (result.released) sfx.pulse(result.comboLevel);
        publish();
    };
    const releaseRef = useRef(releaseNow);
    releaseRef.current = releaseNow;

    const pressCell = (x: number, y: number): void => {
        if (stateRef.current.charge !== null) return;
        if (!isSolidCell(x, y)) return;
        stateRef.current = beginCharge(stateRef.current, { x, y }, Date.now());
        sfx.chargeStart();
        if (modeRef.current === "full") startTimer();
        publish();
    };

    const drag = (event: { x: number; y: number }): void => {
        if (stateRef.current.charge === null) return;
        const origin = boxRef.current;
        if (origin === null) return;
        const localX = event.x - origin.x;
        const localY = event.y - origin.y;
        if (
            localX < 0 ||
            localX >= LOGO_WIDTH ||
            localY < 0 ||
            localY >= LOGO_HEIGHT
        ) {
            releaseRef.current();
        }
    };

    // Idle shimmer is the only resting state allowed to run a timer.
    useEffect(() => {
        if (config.idle && modeRef.current === "full") startTimer();
        if (modeRef.current !== "full") stopTimer();
    }, [config.idle, mode]);

    // Window blur releases a held press immediately.
    useEffect(() => {
        const onBlur = (): void => releaseRef.current();
        renderer.on(CliRenderEvents.BLUR, onBlur);
        return () => {
            renderer.off(CliRenderEvents.BLUR, onBlur);
        };
    }, [renderer]);

    // Unmount: clear the frame timer and stop any charge sound.
    useEffect(() => {
        return () => {
            stopTimer();
            sfx.chargeStop();
        };
    }, []);

    if (mode === "hidden") return null;

    const fgBase = theme.primary.muted;
    if (mode === "compact") {
        return (
            <text
                fg={fgBase}
                attributes={TextAttributes.BOLD}
                selectable={false}
                content={LOGO_COMPACT}
            />
        );
    }

    const intensities = computeIntensities(pulseState, now, config);
    const stops = config.enhanced
        ? [fgBase, theme.primary.base, theme.text.base, "#ffffff"]
        : [fgBase, theme.text.base];

    return (
        <box
            ref={boxRef}
            flexDirection="column"
            onMouseUp={(event) => {
                if (event.button === 0) releaseNow();
            }}
            onMouseDrag={drag}
        >
            {LOGO_ROWS.map((line, y) => (
                <box key={y} flexDirection="row">
                    {Array.from(line).map((char, x) => {
                        if (char === " ") {
                            return (
                                <text key={x} selectable={false}>
                                    {" "}
                                </text>
                            );
                        }
                        const intensity = intensities[y * LOGO_WIDTH + x] ?? 0;
                        const fg =
                            intensity <= 0.001
                                ? fgBase
                                : gradientColor(stops, intensity);
                        const bg = mixColor(
                            theme.background.base,
                            fg,
                            0.25 + 0.45 * Math.min(1, intensity),
                        );
                        return (
                            <text
                                key={x}
                                fg={fg}
                                bg={bg}
                                attributes={TextAttributes.BOLD}
                                selectable={false}
                                onMouseDown={(event) => {
                                    if (event.button !== 0) return;
                                    event.stopPropagation();
                                    pressCell(x, y);
                                }}
                                onMouseDrag={drag}
                            >
                                {char}
                            </text>
                        );
                    })}
                </box>
            ))}
        </box>
    );
}

const plugin: TuiPlugin = {
    id: "nova.tui.logo-pulse",
    tui(api, options) {
        const config = parseConfig(options);
        const sfx = createSfx(config);
        api.lifecycle.onDispose(() => {
            sfx.dispose();
        });
        api.slots.register({
            slots: {
                home_logo: (ctx) => (
                    <LogoPulse theme={ctx.theme} config={config} sfx={sfx} />
                ),
            },
        });
    },
};

export default plugin;
