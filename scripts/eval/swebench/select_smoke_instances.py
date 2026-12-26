#!/usr/bin/env python3
"""Select the 2 smoke instances from SWE-bench_Verified.

Selection rule (deterministic): sort all Verified test instances by
(len(problem_statement), instance_id) ascending and take the first 2.
Rationale: smoke verifies the pipeline, not the score; shortest issue
text minimises agent turns/tokens per instance. Writes metadata only
(no gold patch, no test patch) to the output JSON.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from datasets import load_dataset

DATASET = "princeton-nlp/SWE-bench_Verified"
KEEP = (
    "instance_id", "repo", "base_commit", "version", "environment_setup_commit",
    "FAIL_TO_PASS", "PASS_TO_PASS", "image", "log_parser", "eval_type",
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", default="scripts/eval/swebench/results-smoke/smoke_instances.json")
    ap.add_argument("--count", type=int, default=2)
    args = ap.parse_args()

    ds = load_dataset(DATASET, split="test")
    rows = sorted(ds, key=lambda r: (len(r["problem_statement"]), r["instance_id"]))
    picked = [r for r in rows[: args.count]]
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = []
    for r in picked:
        entry = {k: r.get(k) for k in KEEP if k in r}
        entry["problem_statement_len"] = len(r["problem_statement"])
        entry["problem_statement"] = r["problem_statement"]
        meta.append(entry)
        print(f"{entry['instance_id']} repo={entry.get('repo')} "
              f"issue_len={entry['problem_statement_len']} "
              f"image={entry.get('image')}")
    out.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"wrote {out} ({len(meta)} instances)")


if __name__ == "__main__":
    main()
