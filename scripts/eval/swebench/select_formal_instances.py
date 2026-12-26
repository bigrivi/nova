#!/usr/bin/env python3
"""Select the formal pilot's stratified 30 instances from SWE-bench_Verified.

Deterministic rule (seed recorded in the manifest):
  * Pool: Verified test split (500). Smoke ids sympy__sympy-20916 and
    django__django-16819 are excluded from sampling.
  * Allocation: per-repo quota proportional to the pool share
    (quota = 30 * repo_pool_count / 500), rounded by largest remainder
    so the total is exactly 30. Repos with quota < 1 may receive 0
    (seaborn, flask, requests at this target size).
  * Within a repo: order by sha256(f"{SEED}:{instance_id}") ascending
    and take the allocated count.
  * Manifest order: round-robin across repos (largest quota first) so
    each batch of 6 is repo-mixed; batch = position // 6 + 1 (5 batches).

Writes metadata only -- no gold patch, no test patch, no problem text.
Offline self-checks: no duplicate ids, smoke ids absent, every selected
instance has a non-empty FAIL_TO_PASS list.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

DATASET = "princeton-nlp/SWE-bench_Verified"
SEED = 20261226
TARGET = 30
BATCH_SIZE = 6
EXCLUDED = ("sympy__sympy-20916", "django__django-16819")


def _hash_key(instance_id: str) -> str:
    """Deterministic ordering key for one instance id."""
    return hashlib.sha256(f"{SEED}:{instance_id}".encode()).hexdigest()


def _as_list(value: object) -> list:
    """Coerce a dataset FAIL_TO_PASS/PASS_TO_PASS field to a list."""
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def main() -> None:
    """Select instances and write results-formal/manifest.json."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--output",
        default="scripts/eval/swebench/results-formal/manifest.json",
    )
    ap.add_argument("--target", type=int, default=TARGET)
    args = ap.parse_args()

    from datasets import load_dataset

    ds = load_dataset(DATASET, split="test")
    pool_counts = Counter(r["repo"] for r in ds)
    total_pool = len(ds)

    # Largest-remainder allocation proportional to pool share.
    quotas = {repo: args.target * n / total_pool for repo, n in pool_counts.items()}
    alloc = {repo: int(q) for repo, q in quotas.items()}
    shortfall = args.target - sum(alloc.values())
    by_remainder = sorted(quotas, key=lambda r: (-(quotas[r] - alloc[r]), r))
    for repo in by_remainder[:shortfall]:
        alloc[repo] += 1

    by_repo: dict[str, list] = defaultdict(list)
    for row in ds:
        if row["instance_id"] not in EXCLUDED:
            by_repo[row["repo"]].append(row)

    selected_by_repo: dict[str, list] = {}
    for repo, rows in by_repo.items():
        ordered = sorted(rows, key=lambda r: _hash_key(r["instance_id"]))
        selected_by_repo[repo] = ordered[: alloc.get(repo, 0)]

    # Round-robin across repos, largest allocation first (repo name breaks ties).
    repo_order = sorted(alloc, key=lambda r: (-alloc[r], r))
    ordered_selected: list[tuple[str, dict]] = []
    depth = 0
    while len(ordered_selected) < args.target:
        progressed = False
        for repo in repo_order:
            picked = selected_by_repo.get(repo, [])
            if depth < len(picked):
                ordered_selected.append((repo, picked[depth]))
                progressed = True
        if not progressed:  # pragma: no cover - allocation guarantees enough rows
            break
        depth += 1

    instances = []
    for idx, (repo, row) in enumerate(ordered_selected):
        fail_to_pass = _as_list(row["FAIL_TO_PASS"])
        pass_to_pass = _as_list(row["PASS_TO_PASS"])
        instances.append(
            {
                "instance_id": row["instance_id"],
                "repo": row["repo"],
                "base_commit": row["base_commit"],
                "version": row.get("version"),
                "FAIL_TO_PASS_count": len(fail_to_pass),
                "PASS_TO_PASS_count": len(pass_to_pass),
                "stratum_index": idx + 1,
                "selection_rank_within_repo": (
                    selected_by_repo[repo].index(row) + 1
                    if row in selected_by_repo[repo]
                    else None
                ),
                "batch": idx // BATCH_SIZE + 1,
                "batch_position": idx % BATCH_SIZE + 1,
            }
        )

    # Offline self-checks.
    ids = [i["instance_id"] for i in instances]
    assert len(ids) == len(set(ids)), "duplicate instance ids"
    assert not (set(ids) & set(EXCLUDED)), "smoke instance leaked into manifest"
    assert all(i["FAIL_TO_PASS_count"] >= 1 for i in instances), "empty FAIL_TO_PASS"
    assert len(instances) == args.target, f"target {args.target}, got {len(instances)}"

    distribution = [
        {
            "repo": repo,
            "pool_count": pool_counts[repo],
            "pool_share": round(pool_counts[repo] / total_pool, 4),
            "allocated": alloc.get(repo, 0),
            "allocated_share": round(alloc.get(repo, 0) / args.target, 4),
        }
        for repo in sorted(pool_counts, key=lambda r: (-pool_counts[r], r))
    ]
    manifest = {
        "dataset": DATASET,
        "split": "test",
        "seed": SEED,
        "hash_formula": "sha256(f'{seed}:{instance_id}') ascending within repo",
        "target_total": args.target,
        "pool_total": total_pool,
        "excluded_smoke_ids": list(EXCLUDED),
        "allocation_rule": (
            "per-repo quota = target * repo_pool_count / pool_total, "
            "largest-remainder rounding to exactly target; within repo "
            "sha256(seed:instance_id) ascending; manifest order is "
            "round-robin across repos (largest allocation first); "
            "batch = manifest position chunked by 6"
        ),
        "batch_size": BATCH_SIZE,
        "distribution": distribution,
        "instances": instances,
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    for d in distribution:
        print(f"{d['repo']:28s} pool={d['pool_count']:3d} allocated={d['allocated']}")
    for i in instances:
        print(
            f"batch{i['batch']} #{i['stratum_index']:2d} {i['instance_id']} "
            f"F2P={i['FAIL_TO_PASS_count']} P2P={i['PASS_TO_PASS_count']}"
        )
    print(f"wrote {out} ({len(instances)} instances)")


if __name__ == "__main__":
    main()
