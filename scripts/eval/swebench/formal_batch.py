#!/usr/bin/env python3
"""Run one formal batch from manifest.json: patch -> official harness grade.

Resumable: an instance with patch + grade.json already present is skipped;
an instance with only a patch is graded without re-running Nova. A failed
instance is recorded and the batch continues; two consecutive image-pull
failures stop the batch (systemic environment error).

Image handling reuses the smoke topology: canonical swebench amd64 image
first (docker hub, then docker.1ms.run / hub.rat.dev mirrors with retag),
arm64 image as Nova-only fallback (harness then uses --force_rebuild).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
MODEL_NAME = "nova/magpie-auto-deepseek-v4.1-flash"
MIRRORS = ("docker.1ms.run", "hub.rat.dev")


def image_name(instance_id: str, arch: str) -> str:
    """Canonical harness image name for one instance/arch."""
    lowered = instance_id.lower().replace("__", "_1776_")
    return f"swebench/sweb.eval.{arch}.{lowered}:latest"


def run(cmd: list[str], timeout: int | None = None, env: dict | None = None) -> tuple[int, float]:
    """Run a subprocess, returning (returncode, elapsed seconds)."""
    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, timeout=timeout, env=env, check=False)
        return proc.returncode, time.monotonic() - start
    except subprocess.TimeoutExpired:
        return 124, time.monotonic() - start
    except OSError as exc:
        print(f"spawn failed {cmd[0]}: {exc}", flush=True)
        return 127, time.monotonic() - start


def image_present(name: str) -> bool:
    """True when the image exists in the local daemon."""
    return subprocess.run(
        ["docker", "image", "inspect", name],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    ).returncode == 0


def ensure_image(instance_id: str, pull_timeout: int) -> tuple[str | None, str | None]:
    """Return (platform, pull_mode) -- pull_mode is 'pull', 'arm64-pull', or None."""
    amd64 = image_name(instance_id, "x86_64")
    refs = [amd64] + [f"{m}/{amd64}" for m in MIRRORS]
    if image_present(amd64):
        return "linux/amd64", "present"
    for ref in refs:
        print(f"  pull {ref} (timeout {pull_timeout}s)", flush=True)
        rc, elapsed = run(["docker", "pull", "--platform", "linux/amd64", ref], pull_timeout)
        print(f"  pull rc={rc} elapsed={elapsed:.0f}s ref={ref}", flush=True)
        if rc == 0:
            if ref != amd64:
                run(["docker", "tag", ref, amd64])
            return "linux/amd64", "pull"
    arm64 = image_name(instance_id, "arm64")
    if image_present(arm64):
        return "linux/arm64", "arm64-present"
    for ref in [arm64] + [f"{m}/{arm64}" for m in MIRRORS]:
        print(f"  pull (arm64 fallback) {ref}", flush=True)
        rc, elapsed = run(["docker", "pull", "--platform", "linux/arm64", ref], pull_timeout)
        print(f"  pull rc={rc} elapsed={elapsed:.0f}s ref={ref}", flush=True)
        if rc == 0:
            if ref != arm64:
                run(["docker", "tag", ref, arm64])
            return "linux/arm64", "arm64-pull"
    return None, None


def read_json(path: Path) -> dict:
    """Read a JSON file, returning {} when absent or unreadable."""
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def parse_report(results_dir: Path, run_id: str) -> dict:
    """Concatenate the harness report json(s) for one run id."""
    report_dir = results_dir / f"report-{run_id}"
    merged: dict = {}
    if report_dir.exists():
        for path in sorted(report_dir.glob("*.json")):
            merged.update(read_json(path))
    return merged


def write_progress(results_dir: Path, batch: int, ids: list[str]) -> dict:
    """Recompute and write results-formal/progress.json from on-disk artefacts."""
    instances: dict[str, dict] = {}
    resolved = 0
    graded = 0
    for iid in ids:
        inst = results_dir / iid
        grade = read_json(inst / "grade.json")
        meta = read_json(inst / "run_meta.json")
        usage = read_json(inst / "usage.json")
        res = grade.get("resolved")
        if grade:
            graded += 1
            resolved += 1 if res is True else 0
        instances[iid] = {
            "resolved": res,
            "patch_bytes": meta.get("patch_bytes"),
            "nova_elapsed_s": meta.get("nova_elapsed_s"),
            "grade_elapsed_s": grade.get("elapsed_s"),
            "tokens": usage.get("tokens"),
            "failure_mode": grade.get("failure_mode") or meta.get("failure_mode"),
        }
    times = [v["nova_elapsed_s"] for v in instances.values() if v["nova_elapsed_s"]]
    progress = {
        "batch": batch,
        "batch_total": len(ids),
        "graded": graded,
        "resolved": resolved,
        "mean_nova_elapsed_s": round(statistics.mean(times), 1) if times else None,
        "instances": instances,
    }
    (results_dir / "progress.json").write_text(
        json.dumps(progress, indent=2, ensure_ascii=False) + "\n"
    )
    return progress


def grade_instance(results_dir: Path, iid: str, platform: str | None) -> dict:
    """Grade one patched instance; pull mode first, --force_rebuild fallback."""
    inst = results_dir / iid
    predictions = results_dir / f"predictions-{iid}.jsonl"
    py = SCRIPT_DIR / ".venv-harness/bin/python"
    run(
        [str(py), str(SCRIPT_DIR / "make_predictions.py"), iid,
         "--results-dir", str(results_dir), "--output", str(predictions)]
    )
    run_id = f"formal-{iid}"
    attempts = []
    total_elapsed = 0.0
    modes = ["pull"] if platform == "linux/amd64" else []
    modes.append("build")
    report: dict = {}
    failure_mode = None
    for mode in modes:
        env = dict(os.environ)
        env["RESULTS_DIR"] = str(results_dir)
        env["PREDICTIONS"] = str(predictions)
        env["MODE"] = mode
        env["HF_ENDPOINT"] = env.get("HF_ENDPOINT", "https://hf-mirror.com")
        rc, elapsed = run(
            ["bash", str(SCRIPT_DIR / "smoke_evaluate.sh"), run_id, iid], env=env
        )
        total_elapsed += elapsed
        report = parse_report(results_dir, run_id)
        attempts.append({"mode": mode, "rc": rc, "elapsed_s": round(elapsed, 1)})
        if report:
            break
        failure_mode = "harness_environment_error"
    harness_log = results_dir / f"harness_{run_id}.log"
    if harness_log.exists():
        lines = harness_log.read_text(errors="replace").splitlines()
        (inst / "harness_tail.log").write_text("\n".join(lines[-300:]) + "\n")
    resolved = None
    if iid in report.get("resolved_ids", []):
        resolved = True
    elif report:
        resolved = False
        failure_mode = None if (inst / "patch").stat().st_size > 0 else "empty_patch"
        if iid in report.get("error_ids", []):
            failure_mode = "harness_error_ids"
    grade = {
        "instance_id": iid,
        "run_id": run_id,
        "model_name_or_path": MODEL_NAME,
        "resolved": resolved,
        "failure_mode": failure_mode,
        "attempts": attempts,
        "elapsed_s": round(total_elapsed, 1),
        "report": report,
    }
    (inst / "grade.json").write_text(json.dumps(grade, indent=2, ensure_ascii=False) + "\n")
    return grade


def main() -> int:
    """Batch entry point: python formal_batch.py --batch 1 [--force]."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--manifest", default=str(SCRIPT_DIR / "results-formal/manifest.json"))
    ap.add_argument("--results-dir", default=str(SCRIPT_DIR / "results-formal"))
    ap.add_argument("--wall-seconds", default="1800")
    ap.add_argument("--pull-timeout", type=int, default=1800)
    ap.add_argument("--force", action="store_true", help="re-run even when artefacts exist")
    args = ap.parse_args()

    results_dir = Path(args.results_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    ids = [i["instance_id"] for i in manifest["instances"] if i["batch"] == args.batch]
    print(f"batch {args.batch}: {ids}", flush=True)
    write_progress(results_dir, args.batch, ids)

    consecutive_pull_failures = 0
    for iid in ids:
        inst = results_dir / iid
        inst.mkdir(parents=True, exist_ok=True)
        patch = inst / "patch"
        grade_file = inst / "grade.json"
        meta_file = inst / "run_meta.json"
        if patch.exists() and grade_file.exists() and not args.force:
            print(f"skip {iid}: patch+grade present", flush=True)
            continue

        meta = read_json(meta_file) if not args.force else {}
        platform = meta.get("platform")
        failure_mode = meta.get("failure_mode")

        if not (patch.exists() and not args.force):
            platform, pull_mode = ensure_image(iid, args.pull_timeout)
            meta["pull_mode"] = pull_mode
            meta["platform"] = platform
            if platform is None:
                meta["failure_mode"] = "image_pull_failed"
                meta["patch_bytes"] = 0
                meta_file.write_text(json.dumps(meta, indent=2) + "\n")
                consecutive_pull_failures += 1
                write_progress(results_dir, args.batch, ids)
                print(f"FAIL(image) {iid}: all pulls failed", flush=True)
                if consecutive_pull_failures >= 2:
                    print("stop batch: 2 consecutive image pull failures", flush=True)
                    break
                continue
            consecutive_pull_failures = 0
            env = dict(os.environ)
            env["RESULTS_DIR"] = str(results_dir)
            env["PLATFORM"] = platform
            env["WALL_SECONDS"] = args.wall_seconds
            env["HF_ENDPOINT"] = env.get("HF_ENDPOINT", "https://hf-mirror.com")
            start = time.monotonic()
            rc, _ = run(["bash", str(SCRIPT_DIR / "smoke_run_instance.sh"), iid], env=env)
            meta["nova_elapsed_s"] = round(time.monotonic() - start, 1)
            meta["nova_rc"] = rc
            meta["patch_bytes"] = patch.stat().st_size if patch.exists() else 0
            if not (inst / "usage.json").exists() and (inst / "nova.ndjson").exists():
                run([sys.executable, str(SCRIPT_DIR / "extract_usage.py"),
                     str(inst / "nova.ndjson"), str(inst / "usage.json"),
                     "--exit-code", str(rc), "--instance-id", iid])
            usage = read_json(inst / "usage.json")
            if meta["patch_bytes"] == 0:
                failure_mode = "empty_patch_nova_rc=%s usage_error=%s" % (
                    rc, usage.get("error"))
            meta["failure_mode"] = failure_mode
            meta_file.write_text(json.dumps(meta, indent=2) + "\n")
            print(f"nova {iid}: rc={rc} patch={meta['patch_bytes']}B "
                  f"elapsed={meta['nova_elapsed_s']}s tokens={usage.get('tokens')}", flush=True)
        else:
            print(f"resume {iid}: patch present, grading only", flush=True)
            if not platform:
                amd64 = image_name(iid, "x86_64")
                platform = "linux/amd64" if image_present(amd64) else meta.get("platform")

        grade = grade_instance(results_dir, iid, platform)
        print(f"grade {iid}: resolved={grade['resolved']} "
              f"failure={grade['failure_mode']} elapsed={grade['elapsed_s']}s", flush=True)
        write_progress(results_dir, args.batch, ids)

    progress = write_progress(results_dir, args.batch, ids)
    print(json.dumps({k: progress[k] for k in
                      ("batch", "batch_total", "graded", "resolved", "mean_nova_elapsed_s")},
                     indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
