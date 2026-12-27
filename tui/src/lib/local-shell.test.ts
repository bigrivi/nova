import { describe, expect, test } from "bun:test";
import {
    formatShellResult,
    mergeShellOutput,
    parseBangCommand,
    runLocalCommand,
    shellArgv,
    type SpawnFn,
    type SpawnedProcess,
} from "./local-shell.ts";

function fakeProc(
    stdout: string,
    stderr: string,
    exitCode: number,
    onKill?: () => void,
): SpawnedProcess {
    const stream = (text: string) =>
        new ReadableStream<Uint8Array>({
            start(controller) {
                controller.enqueue(new TextEncoder().encode(text));
                controller.close();
            },
        });
    return {
        stdout: stream(stdout),
        stderr: stream(stderr),
        exited: Promise.resolve(exitCode),
        kill: onKill ?? (() => {}),
    };
}

describe("parseBangCommand", () => {
    test("accepts !cmd and ! cmd", () => {
        expect(parseBangCommand("!echo hi")).toBe("echo hi");
        expect(parseBangCommand("  ! echo hi  ")).toBe("echo hi");
    });

    test("rejects !=, a bare !, and ordinary text", () => {
        expect(parseBangCommand("!= 3")).toBeNull();
        expect(parseBangCommand("!")).toBeNull();
        expect(parseBangCommand("!  ")).toBeNull();
        expect(parseBangCommand("hello")).toBeNull();
    });
});

describe("shellArgv", () => {
    test("uses /bin/sh on posix and cmd.exe on win32", () => {
        expect(shellArgv("echo hi", "darwin")).toEqual(["/bin/sh", "-c", "echo hi"]);
        expect(shellArgv("echo hi", "win32")).toEqual(["cmd.exe", "/c", "echo hi"]);
    });
});

describe("mergeShellOutput", () => {
    test("keeps the tail and flags truncation over the limit", () => {
        const merged = mergeShellOutput("a".repeat(10) + "b".repeat(10), "", 10);
        expect(merged.truncated).toBe(true);
        expect(merged.output.endsWith("b".repeat(10))).toBe(true);
        expect(merged.output).toContain("truncated");
    });

    test("merges stderr after stdout", () => {
        expect(mergeShellOutput("out", "err").output).toBe("out\nerr");
    });
});

describe("formatShellResult", () => {
    test("formats exit code and output, with a (no output) fallback", () => {
        expect(
            formatShellResult("echo hi", { stdout: "hi", stderr: "", exitCode: 0, truncated: false }),
        ).toBe("Ran shell command `echo hi` (exit 0):\n\nhi");
        expect(
            formatShellResult("true", { stdout: "", stderr: "", exitCode: 1, truncated: false }),
        ).toBe("Ran shell command `true` (exit 1):\n\n(no output)");
    });
});

describe("runLocalCommand", () => {
    test("passes argv and cwd to the injected spawn", async () => {
        const seen: { argv?: string[]; cwd?: string } = {};
        const spawn: SpawnFn = (argv, options) => {
            seen.argv = argv;
            seen.cwd = options.cwd;
            return fakeProc("hi\n", "", 0);
        };
        const result = await runLocalCommand("printf hi", "/tmp/ws", spawn);
        expect(seen.argv).toEqual(shellArgv("printf hi"));
        expect(seen.cwd).toBe("/tmp/ws");
        expect(result).toEqual({ stdout: "hi\n", stderr: "", exitCode: 0, truncated: false });
    });

    test("flags truncated output from a long-running command", async () => {
        const long = "x".repeat(40_000);
        const result = await runLocalCommand("yes", "/tmp", () => fakeProc(long, "", 0));
        expect(result.truncated).toBe(true);
        expect(result.stdout).toBe(long);
    });

    test("kills the process when the timeout fires", async () => {
        let killed = false;
        let resolveExited: (code: number) => void = () => {};
        const exited = new Promise<number>((resolve) => {
            resolveExited = resolve;
        });
        const proc: SpawnedProcess = {
            stdout: new ReadableStream({
                start(controller) {
                    controller.close();
                },
            }),
            stderr: new ReadableStream({
                start(controller) {
                    controller.close();
                },
            }),
            exited,
            kill: () => {
                killed = true;
                resolveExited(143);
            },
        };
        const result = await runLocalCommand("sleep 5", "/tmp", () => proc, 10);
        expect(killed).toBe(true);
        expect(result.exitCode).toBe(143);
    });

    test("smoke: real /bin/sh prints hi", async () => {
        const result = await runLocalCommand("printf hi", process.cwd());
        expect(result.stdout).toBe("hi");
        expect(result.exitCode).toBe(0);
        expect(result.truncated).toBe(false);
    });
});
