# Capability checklist: Nova running SWE-bench

Bottom line first: Nova already has the full capability to produce patches
unattended and have them scored under the official harness (smoke 2/2
resolved; see Gate 4 in `SMOKE.md`). Large formal scoring runs are limited by
the execution environment (image pulls, host architecture), not by capability
gaps.

| Capability required to run SWE-bench | Nova status | Evidence |
|---|---|---|
| Unattended single-turn execution (no in-server-process turn driver) | Available: `nova run` runs one turn in-process via `ChatService`, with streaming/JSON/NDJSON output modes | `nova/cli/console.py` `run_prompt`; `tests/test_cli_console.py` |
| Unattended permissions (never stuck on approval) | Available: `--permission-mode dontAsk` (default; refusal instead of waiting) / `acceptEdits`; invalid values are refused at the console layer with exit 1 and never run | `nova/__main__.py`, `nova/cli/console.py`; `SMOKE.md` Gate 3 (`run_task_rc=0`, no permission blockage) |
| Wall-clock cap (stop a runaway turn) | Available: `run_task.sh` wraps the whole turn in GNU `timeout --foreground $WALL_SECONDS`; timeout exits 124 | `run_task.sh`; this round's `DRY_RUN=1` offline dry run verified the assembled command |
| Structured output for downstream consumption | Available: `--output-format ndjson` emits one event per line plus a final `{"type":"result",...}` line (with status/subtype/exitCode/durationMs/sessionId) | `nova/cli/console.py` ndjson branch; `NDJSON_OUT` in `run_task.sh` |
| tokens / cost accounting | Workaround (conditional): `extract_usage.py` takes `usage` from the ndjson result line and normalizes it to input/output/total; with no result line or no usage the fields are null and an `error` is recorded — nothing is fabricated. Premise: the result line carries usage, which depends on the upstream provider reporting it | `extract_usage.py`; `tests/test_swebench_extract_usage.py` (hand-built minimal ndjson sample pins the assertions) |
| Sampling-temperature lock (reproducible scoring) | CLI support exists: `nova run --temperature` (float, 0..2; when the default `None` is used behavior is unchanged verbatim; out-of-range values exit 1 without running), reaching the wire via `ChatRequest.temperature`. Two limitations in the next row | `nova/server/schemas.py` (`ChatRequest`/`RegenerateRequest` `temperature` field, 0..2 validation); `nova/server/chat_service.py` pass-through; `tests/test_cli_console.py` (default None / explicit 0.0 / out-of-range refusal) |
| Temperature coverage | Known limitation: temperature applies only on the main-model path, not on the subagent path; `run_task.sh` already supports passing a `TEMPERATURE` env var through (unset = unchanged behavior), and a DRY_RUN verified the assembled `--temperature` flag | `nova/server/schemas.py` field comment ("main model only"); command assembly in `run_task.sh` (TEMPERATURE dry-run confirmed) |
| Credentials into the container | Workaround: the host `config.json` is mounted read-only into the container -> `run_task.sh` copies it into a throwaway `NOVA_HOME` (chmod 600) -> deleted after use; in the formal layout the credential copy in the persistent directory is deleted before collection and never lands in artifacts. This is a pilot topology, not a product sandbox | Mount/delete sections of `smoke_run_instance.sh`; `SOURCE_CONFIG` handling in `run_task.sh`; `SMOKE.md` Gate 3 |
| Host-side model service reachable | Workaround: the container reaches the host model port via `host.docker.internal:host-gateway`, with the in-container config copy rewriting base_url's `127.0.0.1` | In-container config-rewrite section of `smoke_run_instance.sh`; `SMOKE.md` Gate 3 |
| Workspace and patch harvesting | Available: the external harness prepares the workspace copy, Nova edits it in place, and `git add -A && git diff --cached` inside the container harvests the patch; the script itself never scores | Header comment of `run_task.sh`; harvesting section of `smoke_run_instance.sh`; `results-smoke/*.patch` (430B / 689B) |
| predictions assembly | Available: `make_predictions.py` assembles jsonl with the swebench 4.1.0 keys `instance_id/model_patch/model_name_or_path` (`model_name_text` alias only); this round's offline re-verification over the two smoke patches produced 2 non-empty lines | `make_predictions.py`; `results-smoke/predictions.jsonl` |
| Official harness scoring | Available: a separate `.venv-harness` installs swebench 4.1.0 (5.x is incompatible with the classic Verified schema), `run_evaluation` scores, and both smoke cases came out `resolved=true` | `smoke_evaluate.sh`; `SMOKE.md` Gates 2 and 4 |
| Formal batching and resume | Available: `formal_batch.py` runs by batch from `results-formal/manifest.json` (already patched+graded = skip, patch-only = grade only, failures recorded and continued, stop the batch after 2 consecutive image-pull failures); `progress.json` summarizes progress | `formal_batch.py --help`; `results-formal/manifest.json` (target 30 cases) |
| Images and platform | Known limitation: on this arm64+qemu machine, x86_64 image emulation is 3-10x slower and x86 image pulls are unstable (the django case hung on both mirrors for >30min and was finally scored from a local build); the official harness forces the amd64 platform, so official arm64 images cannot be scored directly (Nova patch-production side only). Prefer an x86 host or a cloud host for large formal runs | `SMOKE.md` Gates 1 and 4, "Extrapolation to 30-50 cases"; image-fallback logic in `formal_batch.py` (amd64 first, arm64 Nova-side only, `--force_rebuild` fallback) |

## Scope statement

- This checklist rests on the 2 smoke cases (`sympy__sympy-20916`,
  `django__django-16819`, both resolved) and this round's offline dry-run
  verification (`run_task.sh` DRY_RUN, `extract_usage.py` sample assertions,
  `make_predictions.py` offline re-verification); no instance was re-scored
  this round.
- Mounting credentials read-only is a pilot topology arrangement, not a
  product-grade sandbox; a formal isolation scheme for sensitive config is
  outside this checklist's capability scope.
