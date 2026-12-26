#!/usr/bin/env python3
"""Assemble harness predictions.jsonl from harvested per-instance patches.

swebench 4.1.0 keys: instance_id / model_patch / model_name_or_path
(model_name_text is carried as an alias for older harness versions).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MODEL_NAME = "nova/magpie-auto-deepseek-v4.1-flash"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("instance_ids", nargs="+")
    ap.add_argument("--results-dir", default="scripts/eval/swebench/results-smoke")
    ap.add_argument("--output", default=None, help="default: <results-dir>/predictions.jsonl")
    args = ap.parse_args()

    out = Path(args.output) if args.output else Path(args.results_dir) / "predictions.jsonl"
    lines = []
    for iid in args.instance_ids:
        patch_file = Path(args.results_dir) / f"{iid}.patch"
        formal_patch = Path(args.results_dir) / iid / "patch"
        if formal_patch.exists():
            patch_file = formal_patch
        patch = patch_file.read_text() if patch_file.exists() else ""
        lines.append({
            "instance_id": iid,
            "model_patch": patch,
            "model_name_or_path": MODEL_NAME,
            "model_name_text": MODEL_NAME,
        })
        print(f"{iid}: patch_bytes={len(patch)}")
    out.write_text("".join(json.dumps(r) + "\n" for r in lines))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
