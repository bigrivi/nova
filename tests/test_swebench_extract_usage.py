"""Offline check for the SWE-bench usage extractor script.

The script lives under scripts/, outside the nova package, so it is loaded
by path. The ndjson sample is the minimal shape ``nova run
--output-format ndjson`` ends with: stream lines, then one result line
carrying usage.
"""

import importlib.util
import json
from pathlib import Path

_SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts/eval/swebench/extract_usage.py"
)
_spec = importlib.util.spec_from_file_location("swebench_extract_usage", _SCRIPT)
assert _spec is not None and _spec.loader is not None
extract_usage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(extract_usage)


def test_extract_usage_reads_result_line_tokens(tmp_path):
    ndjson = tmp_path / "sample.ndjson"
    ndjson.write_text(
        json.dumps({"type": "text-delta", "delta": "hello"})
        + "\n"
        + json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "status": "completed",
                "message": "done",
                "sessionId": "s-test",
                "durationMs": 1234,
                "exitCode": 0,
                "usage": {
                    "inputTokens": 1500,
                    "outputTokens": 250,
                    "totalTokens": 1750,
                },
            }
        )
        + "\n"
    )

    record = extract_usage.extract(ndjson, 0, "test__test-1")

    assert record["tokens"] == {"input": 1500, "output": 250, "total": 1750}
    assert record["status"] == "completed"
    assert record["subtype"] == "success"
    assert record["error"] is None
    assert record["instance_id"] == "test__test-1"
    assert record["session_id"] == "s-test"
    assert record["exit_code"] == 0
