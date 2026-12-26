#!/usr/bin/env python3
"""Deterministically generate the L1 eval datasets (fixed seed, reproducible, no external data).

Writes data/compaction_needles.jsonl and data/memory_cases.jsonl (each: manual-seed dev
cases + program-generated cases; split=dev|holdout assigned by id hash, 80/20 within
stratum), and data/DATASET_META.json. Post-generation self-check: gold values are globally
unique, appear only in their target statement, and do not collide with look-alike
distractor values.

    .venv/bin/python scripts/eval/gen_data.py
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
SEED = 20261224
GEN_VERSION = "v1"
N_GEN = 120  # per task, programmatic (plus 12 manual seeds each)

REGIONS = ["eu-west-1", "eu-west-2", "eu-west-3", "eu-north-1", "eu-south-1",
           "us-east-1", "us-east-5", "us-west-2", "us-west-4", "us-central-1",
           "us-central-2", "ca-central-1", "sa-east-1", "ap-south-1",
           "ap-northeast-1", "ap-northeast-2", "ap-southeast-2",
           "ap-southeast-3", "af-south-1", "me-central-1"]
FIRST = ["maya", "omar", "priya", "tomasz", "lena", "kenji", "aisling", "diego",
         "fatima", "ivan", "zoe", "marcus", "sana", "pavel", "ines", "lars",
         "nora", "rafael", "yuki", "greta", "hassan", "elena", "basil", "orin"]
LAST = ["chen", "haddad", "nair", "wozniak", "frost", "aoki", "ryan", "pardo",
        "aziz", "petrov", "marquez", "toth", "iqbal", "novak", "soler", "vik",
        "lund", "costa", "sato", "holm", "rahman", "grayson", "ortiz", "becker"]
DOMAINS = ["helios-mail.com", "quillmail.net", "kestrel.io", "borelia.com",
           "norvik.se", "sakuraworks.jp", "fenwick.ie", "andeslab.dev",
           "cedarledger.com", "altlab.org", "bastionhq.com"]
ERROR_WORDS = ["KAPPA", "TALOS", "VEGA", "MIRA", "ONYX", "UMLT", "BORE", "SORO",
               "PELI", "QUIL", "RHEA", "TIDAL", "EMBER", "FABLE", "GORGON",
               "HERALD", "IRIS", "JUNIPER", "KESTREL", "LUMEN", "MANTIS"]
TOPICS = ["checkout migration", "search index rebuild", "release train",
          "warehouse backfill", "identity rotation", "transcoding pipeline",
          "ticket routing", "firmware rollout", "ledger reconciliation",
          "model retrain", "audit remediation", "failover drill",
          "cache warm-up", "notification fan-out", "pricing experiment",
          "document ingestion", "session migration", "feature flag cleanup",
          "log retention sweep", "webhook replatforming"]
DEVICES = ["vault", "shardset", "buildlane", "ledger", "keyring", "rendergate",
           "queue", "flashbay", "modelreef", "auditlantern", "failover",
           "backup", "proxy", "indexer", "signer"]
DEVICE_WORDS = ["custodian", "alder", "oriole", "pine", "harbor", "lyra",
                "meadow", "cinder", "sable", "fern", "bastion", "ember",
                "willow", "cobalt", "tundra", "mesa", "quartz", "velvet"]
TIERS = ["short", "medium", "long"]
POSITIONS = ["head", "head", "middle", "middle", "tail", "tail"]
TYPES = ["region", "email", "error_code", "date", "amount", "person",
         "version", "device"]

_TEMPLATES = {
    "region": ["The {t} service will deploy to region {v}.",
               "Primary region for {t}: {v}.",
               "We chose {v} as the home region for {t}."],
    "email": ["The owner for {t} is {v}.",
              "Approvals for {t} go to {v}.",
              "Escalations about {t}: contact {v}."],
    "error_code": ["Staging failed with {v} during {t}.",
                   "The {t} dry run reported {v}.",
                   "We saw {v} once while testing {t}."],
    "date": ["The {t} deadline is {v}.",
             "Cutover for {t} is scheduled on {v}.",
             "Freeze date for {t}: {v}."],
    "amount": ["The approved budget for {t} is {v}.",
               "{t} is capped at {v}.",
               "Finance allocated {v} to {t}."],
    "person": ["{v} leads the {t} workstream.",
               "Sign-off for {t} rests with {v}.",
               "The {t} reviewer is {v}."],
    "version": ["The {t} rollout pins version {v}.",
                "Baseline build for {t} is {v}.",
                "Downgrade target for {t}: {v}."],
    "device": ["Artifacts for {t} live in {v}.",
               "Traffic for {t} routes through {v}.",
               "The {t} registry is {v}."],
}


def _date(rng: random.Random) -> str:
    return f"{rng.choice([2026, 2027, 2028])}-{rng.randint(1, 12):02d}-" \
           f"{rng.randint(1, 28):02d}"


def _value(rng: random.Random, kind: str, i: int, used: set[str]) -> str:
    tries = 0
    while tries < 500:
        tries += 1
        n = rng.randint(0, 10**9) + i * 7919 + tries
        if kind == "region":
            # 20 base regions x zone letters: combinatorial pool keeps values unique
            v = f"{REGIONS[(i + tries) % len(REGIONS)]}{chr(97 + (n // len(REGIONS)) % 9)}"
        elif kind == "email":
            v = f"{FIRST[n % 24]}.{LAST[(n // 24) % 24]}{'' if tries < 3 else n % 97}@{DOMAINS[n % len(DOMAINS)]}"
        elif kind == "error_code":
            v = f"ERR-{1000 + n % 9000}-{ERROR_WORDS[n % len(ERROR_WORDS)]}"
        elif kind == "date":
            v = _date(rng)
        elif kind == "amount":
            v = f"{10000 + n % 190000} USD"
        elif kind == "person":
            extra = f" {chr(65 + (n // 576) % 26)}." if n >= 576 else ""
            v = f"{FIRST[n % 24].title()}{extra} {LAST[(n // 24) % 24].title()}"
        elif kind == "version":
            v = f"v{n % 40}.{n // 40 % 20}.{n % 97}"
        else:
            v = f"{DEVICES[n % len(DEVICES)]}-{DEVICE_WORDS[(n // 15) % len(DEVICE_WORDS)]}-{n % 48 + 1}"
        if v not in used:
            used.add(v)
            return v
    raise AssertionError(f"value pool exhausted for {kind}")


def _distractor_value(rng: random.Random, kind: str, gold: set[str]) -> str:
    for _ in range(50):
        v = _value(rng, kind, rng.randint(0, 9999), set(gold))
        if v not in gold:
            return v
    raise AssertionError("no distractor")


def _gen_compaction(rng: random.Random, used: set[str] | None = None) -> list[dict]:
    cases, used = [], set(used or ())
    for i in range(N_GEN):
        topic = TOPICS[i % len(TOPICS)]
        tier = TIERS[i % 3]
        facts = []
        for j in range(6):
            kind = TYPES[(i + j) % len(TYPES)]
            v = _value(rng, kind, i * 13 + j, used)
            tpl = _TEMPLATES[kind][(i + j) % len(_TEMPLATES[kind])]
            facts.append({"position": POSITIONS[j], "type": kind, "value": v,
                          "statement": tpl.format(t=topic, v=v)})
        golds = {f["value"] for f in facts}
        distractors = []
        for k in range(2):
            kind = TYPES[(i + 3 + k) % len(TYPES)]
            dv = _distractor_value(rng, kind, golds)
            distractors.append({"type": kind, "value": dv,
                                "statement": f"An older note mentioned {dv} for a superseded plan."})
        cases.append({"id": f"gen-cmp-{i:03d}", "source": f"generated-{GEN_VERSION}",
                      "topic": topic, "length_tier": tier, "facts": facts,
                      "distractors": distractors})
    return cases


_PREFS = [
    ("prefers pytest over unittest for Python tests", "pytest"),
    ("prefers 4-space indentation and never uses tabs", "4-space indentation"),
    ("likes ruff format before every commit", "ruff format"),
    ("always runs ruff check before committing", "ruff check"),
    ("wants concise step-by-step explanations", "step-by-step"),
    ("uses pnpm instead of npm in this monorepo", "pnpm"),
    ("prefers Neovim over VS Code for editing", "Neovim"),
    ("keeps pull requests under 200 changed lines", "under 200 changed lines"),
    ("wants descriptive variable names, no one-letter names", "descriptive variable names"),
    ("asks for trade-offs explained before architecture choices", "trade-offs"),
]
_DECISIONS = [
    ("we decided to use PostgreSQL for the store", "PostgreSQL"),
    ("we decided to migrate the cache to Redis this quarter", "Redis"),
    ("we decided to adopt trunk-based development", "trunk-based development"),
    ("we decided to pin dependencies with a lockfile", "lockfile"),
    ("we decided to move deploys to weekly releases", "weekly releases"),
    ("we decided to drop the legacy REST client", "legacy REST client"),
    ("we decided to shard the index by tenant", "shard the index by tenant"),
    ("we decided to require signed commits", "signed commits"),
    ("we decided to use feature flags for rollouts", "feature flags"),
    ("we decided to archive logs after 90 days", "archive logs after 90 days"),
]
_FACTS = [
    ("my current project is named Falcon", "Falcon"),
    ("I am based in the Portland office", "Portland office"),
    ("the staging environment runs on Kubernetes", "Kubernetes"),
    ("our main datastore is Snowflake", "Snowflake"),
    ("the team owns the billing service", "billing service"),
    ("my editor font size is 14", "font size 14"),
    ("the production region is eu-west-3", "eu-west-3"),
    ("our sprint ceremony is on Tuesdays", "Tuesdays"),
    ("the legacy system is written in Java 8", "Java 8"),
    ("my working hours are 9 to 5 Pacific", "9 to 5 Pacific"),
]
_CONTEXT = [
    ("I am working on the Atlas launch this quarter", "Atlas launch"),
    ("my deadline for the migration is in March", "March"),
    ("I maintain the payments codebase day to day", "payments codebase"),
    ("I am preparing a demo for Friday", "demo for Friday"),
    ("I support the mobile app this release cycle", "mobile app"),
    ("I review data pipelines every morning", "data pipelines"),
    ("I own the search quality project right now", "search quality project"),
    ("I am onboarding two new engineers this month", "onboarding two new engineers"),
    ("I handle on-call for the notifications service", "notifications service"),
    ("I am drafting the Q3 planning doc", "Q3 planning doc"),
]
_MEMORY_CATS = [("preference", _PREFS), ("decision", _DECISIONS),
                ("fact", _FACTS), ("context", _CONTEXT)]
_DISTRACT_TPL = [
    "Maybe someday I might try {v}, who knows.",
    "By the way, lovely weather today.",
    "My colleague prefers {v} for their own work.",
    "Hypothetically, a totally different setup could be fun.",
    "Please fix the typo in that scratch note.",
]


def _gen_memory(rng: random.Random) -> list[dict]:
    cases = []
    for i in range(N_GEN):
        cat, pool = _MEMORY_CATS[i % 4]
        a = pool[i % len(pool)]
        b = pool[(i + 3) % len(pool)]
        distract = [rng.choice(_DISTRACT_TPL).format(v=rng.choice(pool)[1]),
                    rng.choice(_DISTRACT_TPL).format(v=rng.choice(pool)[1])]
        parts = [a[0].capitalize() + ".", b[0].capitalize() + "."] + distract
        rng.shuffle(parts)
        cases.append({
            "id": f"gen-mem-{i:03d}", "source": f"generated-{GEN_VERSION}",
            "category": cat,
            "conversation": " ".join(parts),
            "gold": [{"phrase": a[1], "category": cat},
                     {"phrase": b[1], "category": cat}],
            "should_not_extract": [rng.choice(pool)[1]],
        })
    return cases


def _classify(value: str) -> str:
    if "@" in value:
        return "email"
    if re.fullmatch(r"[a-z]{2}-[a-z]+-\d", value):
        return "region"
    if value.startswith("ERR-"):
        return "error_code"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "date"
    if value.endswith("USD"):
        return "amount"
    if re.fullmatch(r"v\d+\.\d+\.\d+", value):
        return "version"
    if re.search(r"\d", value):
        return "device"
    return "person"


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def _split(cases: list[dict], key) -> None:
    groups: dict[str, list[dict]] = {}
    for c in cases:
        groups.setdefault(key(c), []).append(c)
    for group in groups.values():
        ordered = sorted(group, key=lambda c: hashlib.sha256(c["id"].encode()).hexdigest())
        n_hold = max(1, round(len(ordered) * 0.2)) if len(ordered) >= 5 else 0
        for c in ordered[:n_hold]:
            c["split"] = "holdout"
        for c in ordered[n_hold:]:
            c["split"] = "dev"


def _self_check(compaction: list[dict], memory: list[dict]) -> None:
    seen: set[str] = set()
    for case in compaction:
        texts = [f["statement"] for f in case["facts"]]
        for f in case["facts"]:
            assert f["value"] not in seen, f"dup gold {f['value']}"
            seen.add(f["value"])
            others = " ".join(texts + [d["statement"] for d in case.get("distractors", [])]
                              ).replace(f["statement"], "")
            assert _norm(f["value"]) not in _norm(others), \
                f"gold leaks outside statement: {case['id']} {f['value']}"
            for d in case.get("distractors", []):
                assert d["value"] != f["value"]
        kinds = {f["type"] for f in case["facts"]}
        assert len(kinds) >= 4, case["id"]
    ids = [c["id"] for c in compaction + memory]
    assert len(ids) == len(set(ids))
    assert len(compaction) >= 120 and len(memory) >= 120


def main() -> None:
    rng = random.Random(SEED)
    manual_cmp = [json.loads(x) for x in
                  (DATA / "manual_compaction.jsonl").read_text().splitlines() if x.strip()]
    manual_mem = [json.loads(x) for x in
                  (DATA / "manual_memory.jsonl").read_text().splitlines() if x.strip()]
    for c in manual_cmp:
        c.setdefault("source", "manual-seed")
        c.setdefault("length_tier", "medium")
        for f in c["facts"]:
            f.setdefault("type", _classify(f["value"]))
    for c in manual_mem:
        c.setdefault("source", "manual-seed")
        c.setdefault("category", "preference")
        c["gold"] = [{"phrase": g, "category": "preference"}
                     if isinstance(g, str) else g for g in c["gold"]]

    _seed_values = {f["value"] for c in manual_cmp for f in c["facts"]}
    compaction = manual_cmp + _gen_compaction(rng, _seed_values)
    memory = manual_mem + _gen_memory(rng)
    for c in manual_cmp:
        c["split"] = "dev"
    for c in manual_mem:
        c["split"] = "dev"
    _split([c for c in compaction if c["source"] != "manual-seed"],
           lambda c: c["length_tier"])
    _split([c for c in memory if c["source"] != "manual-seed"],
           lambda c: c["category"])
    _self_check(compaction, memory)

    for name, rows in (("compaction_needles.jsonl", compaction),
                       ("memory_cases.jsonl", memory)):
        (DATA / name).write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
    meta = {
        "dataset_version": GEN_VERSION, "seed": SEED,
        "compaction": {"total": len(compaction),
                       "dev": sum(c["split"] == "dev" for c in compaction),
                       "holdout": sum(c["split"] == "holdout" for c in compaction),
                       "tiers": {t: sum(c.get("length_tier") == t for c in compaction)
                                 for t in TIERS},
                       "needle_types": {t: sum(f.get("type") == t
                                                for c in compaction for f in c["facts"])
                                        for t in TYPES}},
        "memory": {"total": len(memory),
                   "dev": sum(c["split"] == "dev" for c in memory),
                   "holdout": sum(c["split"] == "holdout" for c in memory),
                   "categories": {k: sum(c.get("category") == k for c in memory)
                                  for k, _ in _MEMORY_CATS}},
        "split_rule": "sha256(id) order within stratum, first 20% holdout; manual seeds forced dev",
    }
    (DATA / "DATASET_META.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
