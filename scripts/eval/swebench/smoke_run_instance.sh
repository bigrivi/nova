#!/usr/bin/env bash
# smoke_run_instance.sh -- run Nova inside one official SWE-bench instance
# image and harvest `git diff` as that instance's model_patch.
#
# Topology (gate 3 of the smoke pilot):
#   * Official image swebench/sweb.eval.x86_64.<id>:latest (amd64, emulated
#     under qemu on this arm64 host via colima) provides /testbed + the
#     repo's conda "testbed" env (python/pytest for the agent's shell).
#   * Nova itself needs python >=3.12, which the instance images lack
#     (sympy image: 3.9), so uv installs a 3.12 venv at /opt/novavenv inside
#     the container from the read-only mounted nova+novakit sources.
#     The agent's PATH still puts the testbed conda env first, so shell
#     probes (`python`, `pytest`) run the repo's own interpreter.
#   * Credentials: host ~/.nova/config.json is bind-mounted read-only at
#     /run/config.json; run_task.sh copies it into a throwaway NOVA_HOME
#     inside the container and deletes that dir afterwards. The value is
#     never printed here and never written into results-smoke/.
#
# Usage:
#   scripts/eval/swebench/smoke_run_instance.sh <instance_id>
# Env overrides: WALL_SECONDS (default 1200), SOURCE_CONFIG (default
# ~/.nova/config.json), PROVIDER, MODEL.
#
# Formal layout (RESULTS_DIR basename = results-formal, or OUT_LAYOUT=formal):
#   results-formal/<id>/{patch, nova.ndjson, usage.json, prompt.txt, nova.log,
#                        nova_home/}  -- NOVA_HOME bind-mounted so the session
#   survives container --rm; the copied credential config.json is removed
#   inside the container after the run, before anything is harvested.
#   INSTANCES_FILE defaults to $RESULTS_DIR/manifest.json (metadata only,
#   no problem text) and the prompt is then fetched from the cached
#   Verified dataset by instance_id.
# Smoke layout (default) keeps the original flat files under results-smoke/
# and additionally drops <id>.ndjson + <id>.usage.json beside the patch.
set -u

INSTANCE_ID="${1:?usage: smoke_run_instance.sh <instance_id>}"
WALL_SECONDS="${WALL_SECONDS:-1800}"
SOURCE_CONFIG="${SOURCE_CONFIG:-$HOME/.nova/config.json}"
PROVIDER="${PROVIDER:-magpie}"
MODEL="${MODEL:-auto/deepseek-v4.1-flash}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
OUT_DIR="${RESULTS_DIR:-$SCRIPT_DIR/results-smoke}"
mkdir -p "$OUT_DIR"
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"

case "$(basename "$OUT_DIR")" in
    results-formal) LAYOUT="formal" ;;
    *) LAYOUT="${OUT_LAYOUT:-smoke}" ;;
esac

if [ "$LAYOUT" = "formal" ]; then
    INST_DIR="$OUT_DIR/$INSTANCE_ID"
    mkdir -p "$INST_DIR/nova_home"
    PROMPT_FILE="$INST_DIR/prompt.txt"
    PATCH_FILE="$INST_DIR/patch"
    LOG_FILE="$INST_DIR/nova.log"
    CONTAINER_PATCH_OUT="/out/$INSTANCE_ID/patch"
    CONTAINER_NDJSON_OUT="/out/$INSTANCE_ID/nova.ndjson"
    CONTAINER_USAGE_OUT="/out/$INSTANCE_ID/usage.json"
    INSTANCES_FILE="${INSTANCES_FILE:-$OUT_DIR/manifest.json}"
else
    PROMPT_FILE="$OUT_DIR/${INSTANCE_ID}.prompt.txt"
    PATCH_FILE="$OUT_DIR/${INSTANCE_ID}.patch"
    LOG_FILE="$OUT_DIR/${INSTANCE_ID}.nova.log"
    CONTAINER_PATCH_OUT="/out/${INSTANCE_ID}.patch"
    CONTAINER_NDJSON_OUT="/out/${INSTANCE_ID}.ndjson"
    CONTAINER_USAGE_OUT="/out/${INSTANCE_ID}.usage.json"
    INSTANCES_FILE="${INSTANCES_FILE:-$OUT_DIR/smoke_instances.json}"
fi

# Image name per harness ImageSpec: namespace + lower + "__" -> "_1776_".
IMAGE="swebench/sweb.eval.x86_64.$(printf '%s' "$INSTANCE_ID" | tr 'A-Z' 'a-z' | sed 's/__/_1776_/g'):latest"

# Prompt: issue text + hard constraints (tests are off-limits).
PYBIN="$SCRIPT_DIR/.venv-harness/bin/python"
[ -x "$PYBIN" ] || PYBIN="$(command -v python3)"
"$PYBIN" - "$INSTANCES_FILE" "$INSTANCE_ID" "$PROMPT_FILE" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
rows = data["instances"] if isinstance(data, dict) else data
meta = {m["instance_id"]: m for m in rows}
entry = meta[sys.argv[2]]
issue = entry.get("problem_statement")
if not issue:  # formal manifest carries metadata only; fetch from dataset cache
    from datasets import load_dataset
    ds = load_dataset("princeton-nlp/SWE-bench_Verified", split="test")
    issue = next(r["problem_statement"] for r in ds if r["instance_id"] == sys.argv[2])
tail = """

Instructions:
- Fix the issue above by editing implementation code only.
- Do NOT modify any test files.
- You may run the existing tests to check your fix.
- When you are done, stop. Do not commit anything.
"""
open(sys.argv[3], "w").write(issue.rstrip() + tail)
PY
[ -s "$PROMPT_FILE" ] || { echo "smoke_run_instance.sh: prompt generation failed" >&2; exit 1; }

echo "instance=$INSTANCE_ID image=$IMAGE wall=${WALL_SECONDS}s model=$MODEL layout=$LAYOUT"
START=$(date +%s)
DOCKER_ARGS=()
if [ "$LAYOUT" = "formal" ]; then
    DOCKER_ARGS+=(-v "$INST_DIR/nova_home:/nova-home")
    DOCKER_ARGS+=(-e NOVA_HOME_DIR=/nova-home)
fi
docker run --rm --platform "${PLATFORM:-linux/amd64}" \
  --add-host=host.docker.internal:host-gateway \
  -v "$REPO_ROOT:/src/nova:ro" \
  -v "$REPO_ROOT/../novakit:/src/novakit:ro" \
  -v "$SCRIPT_DIR:/opt/swebench:ro" \
  -v "$SOURCE_CONFIG:/run/config.json:ro" \
  -v "$PROMPT_FILE:/run/prompt.txt:ro" \
  -v "$OUT_DIR:/out" \
  ${DOCKER_ARGS[@]+"${DOCKER_ARGS[@]}"} \
  -e SOURCE_CONFIG=/run/config.json \
  -e PROVIDER="$PROVIDER" -e MODEL="$MODEL" \
  -e WALL_SECONDS="$WALL_SECONDS" \
  -e NOVA_BIN=/opt/novavenv/bin/nova \
  -e PROMPT_FILE=/run/prompt.txt \
  -e INSTANCE_ID="$INSTANCE_ID" \
  -e PATCH_OUT="$CONTAINER_PATCH_OUT" \
  -e NDJSON_OUT="$CONTAINER_NDJSON_OUT" \
  -e USAGE_OUT="$CONTAINER_USAGE_OUT" \
  --entrypoint bash "$IMAGE" -c '
    set -x
    export PATH=/opt/miniconda3/envs/testbed/bin:$PATH
    pip install -q uv || python3 -m pip install -q uv
    uv python install 3.12
    uv venv --python 3.12 /opt/novavenv
    mkdir -p /tmp/src
    tar --exclude=.git --exclude=.venv --exclude=node_modules --exclude=frontend --exclude=tui --exclude=__pycache__ -cf - -C /src nova | tar -xf - -C /tmp/src
    tar --exclude=.git --exclude=.venv --exclude=node_modules --exclude=__pycache__ -cf - -C /src novakit | tar -xf - -C /tmp/src
    uv pip install --python /opt/novavenv/bin/python -e /tmp/src/novakit -e /tmp/src/nova
    /opt/novavenv/bin/nova run --help >/dev/null || exit 99
    cp /run/config.json /tmp/config.json && chmod 600 /tmp/config.json
    python3 - <<PYEOF
import json
p = "/tmp/config.json"
d = json.load(open(p))
opts = d["providers"]["magpie"]["options"]
opts["base_url"] = opts["base_url"].replace("127.0.0.1", "host.docker.internal").replace("localhost", "host.docker.internal")
json.dump(d, open(p, "w"))
PYEOF
    SOURCE_CONFIG=/tmp/config.json /opt/swebench/run_task.sh /testbed
    echo "run_task_rc=$?"
    # formal nova_home persists on the host: never persist the credential copy
    rm -f /nova-home/config.json /tmp/config.json
    cd /testbed
    git add -A
    git diff --cached > "$PATCH_OUT"
    wc -c "$PATCH_OUT"
  ' > "$LOG_FILE" 2>&1
RC=$?
ELAPSED=$(( $(date +%s) - START ))
echo "docker_rc=$RC elapsed=${ELAPSED}s patch_bytes=$(wc -c < "$PATCH_FILE" 2>/dev/null || echo MISSING)"
echo "$INSTANCE_ID elapsed=${ELAPSED}s docker_rc=$RC" >> "$OUT_DIR/timings.txt"
