/** Optional charge/pulse sound effects for the logo pulse plugin.
 *
 *  Sounds are generated as tiny WAVs at runtime and played with the first
 *  available of ffplay/mpv/play/afplay/aplay. Everything is best-effort:
 *  no player, no Bun, or any spawn failure silently disables audio and
 *  never affects the visuals.
 */
import { unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { PulseConfig } from "./pulse.ts";

/** Handle for a spawned sound process. */
export type SfxHandle = {
    chargeStart: () => void;
    chargeStop: () => void;
    pulse: (comboLevel?: number) => void;
    dispose: () => void;
};

const SAMPLE_RATE = 22050;
const PLAYER_CANDIDATES = ["ffplay", "mpv", "play", "afplay", "aplay"] as const;

type PlayerProcess = { kill: () => void };

function noopHandle(): SfxHandle {
    return {
        chargeStart() {},
        chargeStop() {},
        pulse() {},
        dispose() {},
    };
}

/** Encode 16-bit mono PCM samples as a WAV file body. */
function encodeWav(samples: Float32Array): Buffer {
    const buffer = Buffer.alloc(44 + samples.length * 2);
    buffer.write("RIFF", 0, "ascii");
    buffer.writeUInt32LE(36 + samples.length * 2, 4);
    buffer.write("WAVE", 8, "ascii");
    buffer.write("fmt ", 12, "ascii");
    buffer.writeUInt32LE(16, 16);
    buffer.writeUInt16LE(1, 20); // PCM
    buffer.writeUInt16LE(1, 22); // mono
    buffer.writeUInt32LE(SAMPLE_RATE, 24);
    buffer.writeUInt32LE(SAMPLE_RATE * 2, 28);
    buffer.writeUInt16LE(2, 32);
    buffer.writeUInt16LE(16, 34);
    buffer.write("data", 36, "ascii");
    buffer.writeUInt32LE(samples.length * 2, 40);
    for (let i = 0; i < samples.length; i += 1) {
        const clamped = Math.max(-1, Math.min(1, samples[i] ?? 0));
        buffer.writeInt16LE(Math.round(clamped * 32767), 44 + i * 2);
    }
    return buffer;
}

/** Rising, gently trembling tone for the duration of a press. */
function chargeSamples(volume: number): Float32Array {
    const seconds = 4;
    const samples = new Float32Array(SAMPLE_RATE * seconds);
    let phase = 0;
    for (let i = 0; i < samples.length; i += 1) {
        const t = i / SAMPLE_RATE;
        const frequency = 180 + (520 - 180) * (t / seconds);
        phase += (2 * Math.PI * frequency) / SAMPLE_RATE;
        const tremolo = 0.75 + 0.25 * Math.sin(2 * Math.PI * 11 * t);
        samples[i] =
            volume * 0.5 * tremolo * (Math.sin(phase) + 0.3 * Math.sin(2 * phase));
    }
    return samples;
}

/** Short downward chirp on release; higher/brighter for combo levels. */
function pulseSamples(volume: number, comboLevel: number): Float32Array {
    const seconds = 0.45;
    const samples = new Float32Array(Math.ceil(SAMPLE_RATE * seconds));
    const start = 620 + (comboLevel - 1) * 140;
    let phase = 0;
    for (let i = 0; i < samples.length; i += 1) {
        const t = i / SAMPLE_RATE;
        const frequency = start + (170 - start) * (t / seconds);
        phase += (2 * Math.PI * frequency) / SAMPLE_RATE;
        const envelope = Math.exp(-t * 9);
        samples[i] = volume * envelope * Math.sin(phase);
    }
    return samples;
}

function playerArgs(player: string, file: string, looping: boolean): string[] {
    switch (player) {
        case "ffplay":
            return looping
                ? ["ffplay", "-nodisp", "-autoexit", "-stream_loop", "-1", "-i", file]
                : ["ffplay", "-nodisp", "-autoexit", "-i", file];
        case "mpv":
            return looping
                ? ["mpv", "--no-video", "--loop=inf", file]
                : ["mpv", "--no-video", file];
        case "play":
            return ["play", "-q", file];
        case "afplay":
            return ["afplay", file];
        default:
            return ["aplay", "-q", file];
    }
}

/** Create the sound handle for *config*; a no-op when sound is disabled. */
export function createSfx(config: PulseConfig): SfxHandle {
    if (!config.sound) return noopHandle();
    if (typeof Bun === "undefined" || typeof Bun.spawn !== "function") {
        return noopHandle();
    }

    const processes = new Set<PlayerProcess>();
    const tempFiles: string[] = [];
    let disposed = false;
    let chargeProcess: PlayerProcess | null = null;
    let chargeFile: string | null = null;
    let pulseFile: string | null = null;

    const findPlayer = (): string | null => {
        for (const candidate of PLAYER_CANDIDATES) {
            try {
                if (Bun.which(candidate) !== null) return candidate;
            } catch {
                // keep looking
            }
        }
        return null;
    };

    const writeTemp = (name: string, samples: Float32Array): string | null => {
        try {
            const file = join(
                tmpdir(),
                `nova-logo-pulse-${name}-${process.pid}.wav`,
            );
            writeFileSync(file, encodeWav(samples));
            tempFiles.push(file);
            return file;
        } catch {
            return null;
        }
    };

    const spawn = (
        file: string,
        looping: boolean,
    ): PlayerProcess | null => {
        const player = findPlayer();
        if (player === null) return null;
        try {
            const proc = Bun.spawn(playerArgs(player, file, looping), {
                stdin: "ignore",
                stdout: "ignore",
                stderr: "ignore",
            }) as unknown as PlayerProcess;
            processes.add(proc);
            // Fire-and-forget players exit on their own; forget them then.
            void (proc as { exited?: Promise<unknown> }).exited
                ?.then(() => processes.delete(proc))
                .catch(() => processes.delete(proc));
            return proc;
        } catch {
            return null;
        }
    };

    const kill = (proc: PlayerProcess | null): void => {
        if (proc === null) return;
        try {
            proc.kill();
        } catch {
            // already gone
        }
        processes.delete(proc);
    };

    return {
        chargeStart() {
            if (disposed || chargeProcess !== null) return;
            chargeFile ??= writeTemp("charge", chargeSamples(config.volume));
            if (chargeFile === null) return;
            chargeProcess = spawn(chargeFile, true);
        },
        chargeStop() {
            kill(chargeProcess);
            chargeProcess = null;
        },
        pulse(comboLevel = 1) {
            if (disposed) return;
            pulseFile ??= writeTemp(
                "pulse",
                pulseSamples(config.volume, Math.max(1, comboLevel)),
            );
            if (pulseFile === null) return;
            spawn(pulseFile, false);
        },
        dispose() {
            disposed = true;
            for (const proc of [...processes]) kill(proc);
            chargeProcess = null;
            for (const file of tempFiles.splice(0)) {
                try {
                    unlinkSync(file);
                } catch {
                    // best-effort temp cleanup
                }
            }
        },
    };
}
