#!/usr/bin/env python3
"""Extract usage.json from a `nova run --output-format ndjson` file.

Reads the trailing {"type": "result", ...} line and copies its ``usage``
verbatim plus normalised token fields when the raw usage carries
recognisable keys. Missing data is recorded as null with a reason --
never invented.

Args:
    ndjson: path to the ndjson output file.
    output: path for usage.json to write.
    --exit-code: process exit code of the nova run, when known.
    --instance-id: recorded verbatim for traceability.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

INPUT_KEYS = ("inputTokens", "input_tokens", "input", "promptTokens", "prompt_tokens")
OUTPUT_KEYS = ("outputTokens", "output_tokens", "output", "completionTokens")
TOTAL_KEYS = ("totalTokens", "total_tokens", "total")


def _pick(usage: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """Return the first present key's value, else None."""
    for key in keys:
        if key in usage:
            return usage[key]
    return None


def extract(ndjson: Path, exit_code: int | None, instance_id: str | None) -> dict[str, Any]:
    """Build the usage record for one ndjson file.

    Args:
        ndjson: ndjson file written by `nova run --output-format ndjson`.
        exit_code: exit code of the wrapping process, if known.
        instance_id: SWE-bench instance id, if known.

    Returns:
        Dict suitable for usage.json; usage fields are null with an
        ``error`` note when extraction is impossible.
    """
    record: dict[str, Any] = {
        "instance_id": instance_id,
        "ndjson": str(ndjson),
        "exit_code": exit_code,
        "status": None,
        "subtype": None,
        "duration_ms": None,
        "session_id": None,
        "usage_raw": None,
        "tokens": {"input": None, "output": None, "total": None},
        "error": None,
    }
    if not ndjson.exists() or ndjson.stat().st_size == 0:
        record["error"] = "ndjson_missing_or_empty"
        return record
    result: dict[str, Any] | None = None
    last_usage: Any = None
    parse_errors = 0
    for line in ndjson.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            parse_errors += 1
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            result = obj
        if isinstance(obj, dict) and "usage" in obj:
            last_usage = obj["usage"]
    if parse_errors:
        record["ndjson_parse_errors"] = parse_errors
    if result is None:
        record["error"] = "no_result_line_in_ndjson"
        if last_usage is not None:
            record["usage_raw"] = last_usage
        return record
    record["status"] = result.get("status")
    record["subtype"] = result.get("subtype")
    record["duration_ms"] = result.get("durationMs")
    record["session_id"] = result.get("sessionId")
    if exit_code is None and isinstance(result.get("exitCode"), int):
        record["exit_code"] = result["exitCode"]
    usage = result.get("usage", last_usage)
    if usage is None:
        record["error"] = "result_line_has_no_usage"
        return record
    record["usage_raw"] = usage
    if isinstance(usage, dict):
        inp = _pick(usage, INPUT_KEYS)
        out = _pick(usage, OUTPUT_KEYS)
        tot = _pick(usage, TOTAL_KEYS)
        if tot is None and isinstance(inp, int) and isinstance(out, int):
            tot = inp + out
        record["tokens"] = {"input": inp, "output": out, "total": tot}
        if inp is None and out is None:
            record["error"] = "usage_present_but_no_recognised_token_keys"
    else:
        record["error"] = f"usage_not_a_dict:{type(usage).__name__}"
    return record


def main() -> None:
    """CLI entry point."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("ndjson")
    ap.add_argument("output")
    ap.add_argument("--exit-code", type=int, default=None)
    ap.add_argument("--instance-id", default=None)
    args = ap.parse_args()
    record = extract(Path(args.ndjson), args.exit_code, args.instance_id)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(record["tokens"]), "error=", record["error"])


if __name__ == "__main__":
    main()
