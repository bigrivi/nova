# SWE-bench smoke pilot results (2026-12-25)

2 cases; verifies only the "Nova produces a patch unattended -> official harness scores it" pipeline. Not the formal pilot.

| Gate | Status | Notes |
|---|---|---|
| 1 Docker | Pass (alternative topology) | Docker Desktop unavailable: `/Applications/Docker.app` does not exist, the Caskroom entry is a broken symlink, and `open -a Docker` reports Unable to find application. Switched to the locally installed colima 0.10.3 to run the daemon (4C/8G, including qemu x86_64 emulation). Two VM network fixes were also needed: `/etc/resolv.conf` pointed at a non-running systemd-resolved stub (`::1:53` connection refused) -> rewritten to 223.5.5.5/192.168.1.1; direct docker.io pulls timed out -> images were pulled with the `docker.1ms.run` / `hub.rat.dev` prefixes and retagged. |
| 2 harness + data | Pass | A separate venv `scripts/eval/swebench/.venv-harness` (gitignored) installs swebench **4.1.0** (5.x is the new task format and is incompatible with the classic Verified schema; 4.1.0 predictions keys are `instance_id/model_patch/model_name_or_path`, with `model_name_text` carried only as an alias). Direct HF access timed out; `HF_ENDPOINT=https://hf-mirror.com` worked. Selection rule: from Verified (test, 500) take the first 2 by ascending `(len(problem_statement), instance_id)`, giving `sympy__sympy-20916` (143 chars) and `django__django-16819` (146 chars). Selection script `select_smoke_instances.py`; metadata in `results-smoke/smoke_instances.json` (no gold patch included). |
| 3 Produce patch | Pass | `smoke_run_instance.sh`: inside the official image, uv installs CPython 3.12 + Nova (editable install of a mounted source copy); the agent's `python/pytest` run in the image's testbed conda env. magpie listens on the host at `127.0.0.1:3425`, reachable from inside the container only via `--add-host=host.docker.internal:host-gateway` plus replacing base_url in the in-container config copy (first attempt verbatim: `Cannot connect to host 127.0.0.1:3425`). `run_task.sh` wall clock 1800s, `--permission-mode acceptEdits --provider magpie --model auto/deepseek-v4.1-flash`; both cases finished `run_task_rc=0` with no permission blockage; `git add -A && git diff --cached` extracts the patch. sympy patch 430B (220s, including qemu-emulated install); django patch 689B (109s, in the native arm64 image). Credentials are mounted read-only from `~/.nova/config.json`; the in-container copy is discarded after use and never lands in artifacts. |
| 4 Scoring | Pass (2/2 resolved) | Official harness `run_evaluation` (`-d princeton-nlp/SWE-bench_Verified -s test --max_workers 1`). sympy: pull mode, 30.6s, `patch_successfully_applied=true, resolved=true`, FAIL_TO_PASS `test_super_sub` ✓, PASS_TO_PASS `test_requires_partial` ✓. django: the x86_64 image hung on both mirrors (>30min, zero progress) and the arm64 image can only solve the Nova side (the harness rejects the platform mismatch: `was found but does not provide the specified platform (linux/amd64)`), so scoring finally used a locally built x86_64 image with `--force_rebuild -n none`, 302s (including build), `resolved=true`, FAIL_TO_PASS `test_add_remove_index` ✓, all 38 PASS_TO_PASS ✓. |
| 5 Accounting | See below | tokens/cost not captured (`run_task.sh` text output has no usage, and container `--rm` discards the session DB) — switch to ndjson output and persist NOVA_HOME before the formal pilot. |

## Measured time and disk usage

- Image pulls: sympy x86_64 3.99GB / 94s (1ms mirror); django arm64 3.76GB in ~15min (including one stall on the last 293MB layer, resumed via rat.dev); django x86_64 pull failed (mirror hung), replaced by a local build in ~5min (base+env+instance, under qemu).
- Nova containers end to end: sympy 220s (x86_64 qemu, including uv installing Python 3.12 + Nova dependencies); django 109s (native arm64).
- Harness scoring: sympy 30.6s; django 302s (build + tests).
- Local image usage ~22GB (including duplicate tags from multiple mirrors); disk free 541Gi.

## Extrapolation to 30-50 cases (formal pilot)

- Disk: instance images ~4GB/case; keeping all 50 costs ~200GB; with the harness default cache_level cleanup of instance layers, only base/env remain (~40-80GB across the 12 repos / ~20 versions in Verified).
- Time: trivial cases take Nova 2-4min; at the 1800s wall-clock cap, estimate a median 10-30min/case, 50 cases serial 8-25h, 4-way parallel ~2-6h (on this machine x86_64 images run on arm64 via qemu, slowing the test phase 3-10x; a native x86_64 host would be much faster). First image pull/build 1-10min/case (network-dependent; django x86_64 hung completely on this network, so a fallback build path is needed).
- Cost: tokens were not captured this round, so no extrapolation is possible; the formal pilot must add ndjson usage first.
- Known hard constraint: harness 4.1.0 defaults to `arch=x86_64` and forces the platform when creating containers, so official arm64 images cannot be used for scoring directly (only for the Nova patch-production topology).

## Artifact conventions

- Scripts: `select_smoke_instances.py`, `smoke_run_instance.sh`, `make_predictions.py`, `smoke_evaluate.sh` (this directory).
- Artifacts: `results-smoke/` (the whole directory is gitignored): `smoke_instances.json`, `*.prompt.txt`, `*.patch`, `predictions.jsonl`, `*.nova.log`, `report-*`, `harness_*.log`, `timings.txt`.
- Environment: `.venv-harness/` (gitignored; does not pollute the nova `.venv`).
