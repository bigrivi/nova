#!/usr/bin/env bash
# run_task.sh -- run one SWE-bench task headlessly with Nova, under a wall clock.
#
# Usage:
#   SOURCE_CONFIG=/path/to/config.json \
#   PROVIDER=openai MODEL=gpt-5 \
#   scripts/eval/swebench/run_task.sh <workspace> <prompt words...>
#   SOURCE_CONFIG=/path/to/config.json PROMPT_FILE=task.txt \
#   scripts/eval/swebench/run_task.sh <workspace>
#
# <workspace> is a working copy of the target repo prepared by the caller
# (the external harness): Nova edits it in place and the caller harvests
# `git diff` from it afterwards. This script never scores anything.
#
# Environment (all optional except SOURCE_CONFIG):
#   SOURCE_CONFIG   Path to a config.json holding provider credentials.
#                   Copied into the throwaway NOVA_HOME; never printed,
#                   never written back. Required.
#   PROVIDER        Passed as `nova run --provider` when set.
#   MODEL           Passed as `nova run --model` when set.
#   WALL_SECONDS    Wall-clock budget for the whole turn (default 1800).
#   NOVA_BIN        Nova executable (default: nova on PATH).
#   PERMISSIONS_TEMPLATE
#                   permissions.json template (default: the
#                   permissions.example.json beside this script).
#   PROMPT_FILE     Read the prompt from this file instead of argv.
#   KEEP_TMP        1 = keep the temporary NOVA_HOME (debugging).
#   DRY_RUN         1 = print the assembled command (and where the files
#                   were copied) and exit 0 without running the model.
#
# Exit codes:
#   0    agent turn completed normally
#   124  wall clock expired (GNU timeout kills the process; no --preserve-status)
#   1    nova run failed (error/cancelled frame), or setup failed
#   2    the turn stopped needing a human (input/approval required frame)
#   64   usage error: missing workspace/prompt/SOURCE_CONFIG
#   127  `timeout` or $NOVA_BIN not found
#   Any other non-zero is passed through from `nova run` unchanged.
#
# Two deviations from the naive spelling, both forced by the current CLI
# (see README.md "与现行实现的偏差"):
#   * credentials arrive via $NOVA_HOME/config.json, NOT via a --config
#     path argument: `nova run --config` takes repeatable KEY=VALUE
#     overrides, so `--config <path>.json` would be parsed as a setting
#     named by the path and rejected.
#   * `--permission-mode acceptEdits` is passed as specified, but the
#     flag currently exists only in the parallel lane adding it; until
#     that lands, argparse rejects it with exit 2. The permissions.json
#     `mode` field already accepts acceptEdits, but `nova run` currently
#     hardcodes dontAsk (nova/cli/console.py), so the file alone does
#     not take effect for headless runs yet.
set -u

WALL_SECONDS="${WALL_SECONDS:-1800}"
NOVA_BIN="${NOVA_BIN:-nova}"
PERMISSION_MODE="${PERMISSION_MODE:-acceptEdits}"
KEEP_TMP="${KEEP_TMP:-0}"
DRY_RUN="${DRY_RUN:-0}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PERMISSIONS_TEMPLATE="${PERMISSIONS_TEMPLATE:-$SCRIPT_DIR/permissions.example.json}"

usage() {
    echo "usage: SOURCE_CONFIG=<config.json> run_task.sh <workspace> [prompt...]" >&2
    echo "       prompt from argv, or from \$PROMPT_FILE" >&2
}

# --- prompt + workspace ---------------------------------------------------
WORKSPACE="${1:-}"
if [ -z "$WORKSPACE" ]; then
    usage
    exit 64
fi
shift

if [ -n "${PROMPT_FILE:-}" ]; then
    PROMPT="$(cat "$PROMPT_FILE")"
elif [ "$#" -gt 0 ]; then
    PROMPT="$*"
else
    usage
    exit 64
fi

if [ -z "${SOURCE_CONFIG:-}" ] || [ ! -r "$SOURCE_CONFIG" ]; then
    echo "run_task.sh: SOURCE_CONFIG must point at a readable config.json" >&2
    exit 64
fi
if [ ! -d "$WORKSPACE" ]; then
    echo "run_task.sh: workspace not a directory: $WORKSPACE" >&2
    exit 64
fi
if [ ! -r "$PERMISSIONS_TEMPLATE" ]; then
    echo "run_task.sh: permissions template not readable: $PERMISSIONS_TEMPLATE" >&2
    exit 64
fi
command -v timeout >/dev/null 2>&1 || {
    echo "run_task.sh: GNU timeout not found on PATH (coreutils; the Dockerfile installs it)" >&2
    exit 127
}
command -v "$NOVA_BIN" >/dev/null 2>&1 || {
    echo "run_task.sh: nova binary not found on PATH: $NOVA_BIN" >&2
    exit 127
}

# --- isolated NOVA_HOME ---------------------------------------------------
TMP_NOVA_HOME="$(mktemp -d "${TMPDIR:-/tmp}/nova-swebench.XXXXXXXX")"
cleanup() {
    if [ "$KEEP_TMP" != "1" ]; then
        # only ever the directory mktemp just made for this run
        case "$TMP_NOVA_HOME" in
            */nova-swebench.*) rm -rf -- "$TMP_NOVA_HOME" ;;
        esac
    else
        echo "run_task.sh: keeping NOVA_HOME at $TMP_NOVA_HOME" >&2
    fi
}
trap cleanup EXIT

cp "$PERMISSIONS_TEMPLATE" "$TMP_NOVA_HOME/permissions.json"
cp "$SOURCE_CONFIG" "$TMP_NOVA_HOME/config.json"
chmod 600 "$TMP_NOVA_HOME/config.json"

# --- assemble + run ---------------------------------------------------------
CMD=(timeout --foreground "$WALL_SECONDS"
     "$NOVA_BIN" run
     --workspace "$WORKSPACE"
     --permission-mode "$PERMISSION_MODE")
[ -n "${PROVIDER:-}" ] && CMD+=(--provider "$PROVIDER")
[ -n "${MODEL:-}" ] && CMD+=(--model "$MODEL")
CMD+=("$PROMPT")

if [ "$DRY_RUN" = "1" ]; then
    printf 'NOVA_HOME=%q\n' "$TMP_NOVA_HOME"
    printf '%q ' "${CMD[@]}"
    printf '\n'
    exit 0
fi

NOVA_HOME="$TMP_NOVA_HOME" "${CMD[@]}"
exit $?
