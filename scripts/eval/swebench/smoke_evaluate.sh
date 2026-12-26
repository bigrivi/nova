#!/usr/bin/env bash
# smoke_evaluate.sh -- grade predictions with the official swebench harness.
#
# Usage:
#   scripts/eval/swebench/smoke_evaluate.sh <run_id> <instance_id...>
# Env:
#   MODE=pull   (default) use published swebench/* images (-n swebench);
#               requires the instance images to be present locally under
#               exactly swebench/sweb.eval.x86_64.<id with __->_1776_>:latest
#   MODE=build  local --force_rebuild (-n none): harness builds base/env/
#               instance images itself; needed when registry pulls stall
#               (observed for django x86_64 via CN mirrors, 2026-12-25).
# HF_ENDPOINT defaults to https://hf-mirror.com (huggingface.co unreachable
# from this network during the smoke; unset it where direct access works).
set -u

RUN_ID="${1:?usage: smoke_evaluate.sh <run_id> <instance_id...>}"
shift
[ "$#" -ge 1 ] || { echo "smoke_evaluate.sh: no instance ids" >&2; exit 64; }
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESULTS="${RESULTS_DIR:-$SCRIPT_DIR/results-smoke}"
PREDICTIONS_FILE="${PREDICTIONS:-$RESULTS/predictions.jsonl}"
MODE="${MODE:-pull}"
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"

MODE_ARGS=(-n swebench)
[ "$MODE" = "build" ] && MODE_ARGS=(--force_rebuild True -n none)

"$SCRIPT_DIR/.venv-harness/bin/python" -m swebench.harness.run_evaluation \
  -d princeton-nlp/SWE-bench_Verified -s test \
  -i "$@" \
  -p "$PREDICTIONS_FILE" \
  --max_workers 1 \
  -id "$RUN_ID" \
  "${MODE_ARGS[@]}" \
  --report_dir "$RESULTS/report-$RUN_ID" \
  > "$RESULTS/harness_$RUN_ID.log" 2>&1
RC=$?
echo "harness rc=$RC log=$RESULTS/harness_$RUN_ID.log"
tail -12 "$RESULTS/harness_$RUN_ID.log"
# harness writes logs/run_evaluation/<run_id> under cwd; park them in results.
[ -d "logs/run_evaluation/$RUN_ID" ] && mv "logs/run_evaluation/$RUN_ID" "$RESULTS/harness-logs-$RUN_ID"
rmdir logs/run_evaluation logs 2>/dev/null || true
exit $RC
