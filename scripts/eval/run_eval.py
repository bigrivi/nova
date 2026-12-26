#!/usr/bin/env python3
"""L1 semantic eval: compaction needle fidelity + memory extraction precision (run manually locally, no CI).

    .venv/bin/python scripts/eval/run_eval.py --tasks all
    .venv/bin/python scripts/eval/run_eval.py --model magpie:workbuddy-ai/deepseek-v4.1-flash --tasks compaction

Isolation: temporary NOVA_HOME (copies the real config.json/credentials.json/models.json
without echoing their contents); compaction uses an in-memory (:memory:) SqliteRepository.
Triggering: the harness pins the context limit to 4000 (same approach as
tests/test_compaction_pipeline_gate.py) without changing product code.
Memory goes through the product path UserModel.update; that interface is a no-op without
edits, so each case attaches an unrelated EditSignal (see the report for how this differs
from the product trigger conditions).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from datetime import date, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "data"
DEFAULT_MODEL_SPEC = "magpie:workbuddy-ai/deepseek-v4.1-flash"
WINDOW_TOKENS = 4000
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP = {
    "prefers", "prefer", "preferred", "likes", "like", "always", "use", "uses",
    "using", "please", "want", "wants", "the", "a", "an", "to", "of", "for",
    "in", "on", "my", "me", "i", "when", "with",
}
_SYNONYM = {"four": "4"}


_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d)")


def _strip_thousands_commas(text: str) -> str:
    return _THOUSANDS_RE.sub("", text)


def _tokens(text: str) -> set[str]:
    toks = _TOKEN_RE.findall(_strip_thousands_commas(text).lower())
    return {_SYNONYM.get(t, t) for t in toks} - _STOP


def _norm(text: str) -> str:
    toks = _TOKEN_RE.findall(_strip_thousands_commas(text).lower())
    return " " + " ".join(toks) + " "


def _contains(needle: str, haystack: str) -> bool:
    return _norm(needle) in _norm(haystack)


def _match(gold: str, extracted: str) -> bool:
    g = _tokens(gold)
    return bool(g) and (g <= _tokens(extracted) or _tokens(extracted) <= g)


def _load_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class _EvalLLM:
    """Delegate to the real provider; records usage/time, pins effort, temp retry."""

    def __init__(self, inner, *, effort: str | None, temperature: float | None,
                 call_timeout: int) -> None:
        self._inner = inner
        self._effort = effort
        self._temperature = temperature
        self._call_timeout = call_timeout
        self.calls: list[dict] = []
        self.temperature_actual: float | None = temperature
        self._temp_dropped = False

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def _apply_temp(self, on: bool) -> None:
        opts = getattr(self._inner, "request_options", None)
        if isinstance(opts, dict):
            if on and self._temperature is not None:
                opts["temperature"] = self._temperature
            else:
                opts.pop("temperature", None)

    async def chat_stream(self, messages, model="gpt-4o", tools=None, **kwargs):
        from novakit.llm.provider import Done, Error, TextDelta

        if self._effort:
            kwargs["reasoning_effort"] = self._effort
        kwargs.setdefault("total_timeout_seconds", self._call_timeout)
        attempts = 0
        while True:
            attempts += 1
            self._apply_temp(on=not self._temp_dropped)
            started = time.time()
            chunks: list[str] = []
            final = ""
            error = None
            usage = (None, None)
            try:
                async for ev in self._inner.chat_stream(
                    messages, model=model, tools=tools, **kwargs
                ):
                    if isinstance(ev, TextDelta):
                        chunks.append(ev.content)
                    elif isinstance(ev, Done):
                        final = ev.content or ""
                        usage = (ev.tokens_input, ev.tokens_output)
                        break
                    elif isinstance(ev, Error):
                        error = ev.message
                        break
            except Exception as exc:  # provider transport errors surface as records
                error = f"{type(exc).__name__}: {exc}"
            self.calls.append({
                "model": model, "seconds": round(time.time() - started, 2),
                "tokens_input": usage[0], "tokens_output": usage[1],
                "error": (error or "")[:500] or None, "attempt": attempts,
            })
            if error and not self._temp_dropped and self._temperature is not None \
                    and "temperature" in error.lower():
                self._temp_dropped = True
                self.temperature_actual = None
                continue  # one retry without temperature, recorded above
            if error:
                yield Error(message=error)
            else:
                yield TextDelta(content="".join(chunks) or final)
                yield Done(content="".join(chunks) or final,
                           tokens_input=usage[0], tokens_output=usage[1])
            return


_FILLER = [
    "We reviewed the {t} timeline, dependencies, and open risks in detail.",
    "Capacity planning assumed steady traffic with headroom for spikes.",
    "The team compared rollout options and noted the trade-offs of each.",
    "Monitoring, alerting thresholds, and rollback criteria were discussed.",
    "Stakeholders asked for clearer ownership on every remaining task.",
    "A short rehearsal of the runbook surfaced two documentation gaps.",
    "Costs were re-estimated after the latest vendor quote arrived.",
    "The schedule leaves room for a dry run before anything goes live.",
]
_BULKY_CHARS = 9000


def _pad(topic: str, target: int, salt: int) -> str:
    parts, text = [], ""
    i = salt
    while len(text) < target:
        s = _FILLER[i % len(_FILLER)].format(t=topic)
        parts.append(s)
        text += s + " "
        i += 1
    return text


def _session_messages(case: dict) -> list[tuple[str, str]]:
    topic = case["topic"]
    bulky = {"short": 3500, "medium": _BULKY_CHARS, "long": 18000}.get(
        case.get("length_tier", "medium"), _BULKY_CHARS)
    small = max(400, bulky // 4)
    by_pos = {p: [f for f in case["facts"] if f["position"] == p] for p in ("head", "middle", "tail")}
    stmt = lambda fs: " ".join(f["statement"] for f in fs)  # noqa: E731
    distract = " ".join(d["statement"] for d in case.get("distractors", []))
    return [
        ("user", f"We are planning the {topic}. Key facts: {stmt(by_pos['head'])} "
                 + _pad(topic, 800, 0)),
        ("assistant", "Noted, proceeding. " + _pad(topic, bulky, 1)),
        ("user", f"Continuing the {topic}. Also recorded: {stmt(by_pos['middle'])} "
                 + _pad(topic, small, 2)),
        ("assistant", "Understood. " + _pad(topic, bulky, 3)),
        ("user", f"Status update on the {topic}: {distract} " + _pad(topic, bulky, 4)),
        ("assistant", f"Confirmed. {stmt(by_pos['tail'])} " + _pad(topic, small, 5)),
        ("user", "More status: " + _pad(topic, bulky, 6)),
        ("assistant", "Acknowledged. " + _pad(topic, bulky, 7)),
        ("user", f"RECENT-QUESTION: what should we do next about the {topic}?"),
        ("assistant", "RECENT-ANSWER: proceed step by step."),
    ]


async def _run_compaction_case(case, llm, provider, model) -> dict:
    from novakit.session.models import NewMessage

    import nova.agent.compaction.orchestrator as orch
    import nova.agent.compaction.policy as pol
    from nova.agent.compaction import CompactionController
    from nova.agent.compaction.adapter import NovaCompactor
    from nova.db.config import DatabaseConfig
    from nova.db.sqlite.repository import SqliteRepository
    from nova.session.manager import SessionContext

    orig_o, orig_p = orch.get_context_limit, pol.get_context_limit
    orch.get_context_limit = pol.get_context_limit = lambda m, p: WINDOW_TOKENS
    db = SqliteRepository(DatabaseConfig(path=":memory:"))
    await db.connect()
    started = time.time()
    before_calls = len(llm.calls)
    result = {"id": case["id"], "topic": case.get("topic", ""), "error": None,
              "compacted": False, "facts": [], "summary_excerpt": ""}
    try:
        sid = f"eval-{case['id']}"
        session = SessionContext.create()
        session.id = sid
        await db.save_session(session)
        now = int(time.time() * 1000)
        for i, (role, content) in enumerate(_session_messages(case)):
            await db.add_message(NewMessage(sid, role, content, time_created=now + i))
        live = await db.get_session(sid)
        messages = await db.get_messages(sid)

        async def emit(event, payload):
            return None

        controller = CompactionController(model=model, provider=provider)
        compactor = NovaCompactor(controller, data_source=db, llm=llm, model=model)
        async for _ in compactor.maybe_compact(messages, live, llm, emit):
            pass
        result["compacted"] = bool(compactor.compacted)
        active = await db.get_messages(sid)
        summaries = [m for m in active if m.summary == 1]
        summary_text = summaries[0].content if summaries else ""
        result["summary_excerpt"] = summary_text[:3000]
        for fact in case["facts"]:
            result["facts"].append({
                "position": fact["position"], "type": fact.get("type", "unknown"),
                "value": fact["value"],
                "hit": bool(summary_text) and _contains(fact["value"], summary_text),
            })
        if not result["compacted"]:
            result["error"] = "compaction did not trigger (compacted=False)"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        orch.get_context_limit, pol.get_context_limit = orig_o, orig_p
        await db.close()
    calls = llm.calls[before_calls:]
    result["seconds"] = round(time.time() - started, 2)
    result["tokens_input"] = sum(c["tokens_input"] or 0 for c in calls) or None
    result["tokens_output"] = sum(c["tokens_output"] or 0 for c in calls) or None
    result["call_errors"] = [c["error"] for c in calls if c["error"]]
    if result["call_errors"] and not result["error"]:
        result["error"] = result["call_errors"][0]
    hit = sum(f["hit"] for f in result["facts"])
    result["recall"] = round(hit / len(case["facts"]), 4) if case["facts"] else 0.0
    return result


async def _run_memory_case(case, um, llm) -> dict:
    from nova.learning.skill_extractor import EditSignal, TurnContext

    started = time.time()
    before = len(llm.calls)
    gold_phrases = [g["phrase"] if isinstance(g, dict) else str(g) for g in case["gold"]]
    gold_cats = [g.get("category", case.get("category", "preference"))
                 if isinstance(g, dict) else case.get("category", "preference")
                 for g in case["gold"]]
    result = {"id": case["id"], "gold": gold_phrases, "gold_categories": gold_cats,
              "category": case.get("category", "preference"),
              "should_not_extract": case.get("should_not_extract", []),
              "extracted": [], "error": None}
    try:
        turn = TurnContext(
            session_id=f"eval-{case['id']}",
            messages=[{"role": "user", "content": case["conversation"]}],
            tool_call_count=1,
            edits=[EditSignal(path="notes/status.txt", old_text="draft\n",
                              new_text="final\n")],
        )
        await um.update(f"eval-{case['id']}", turn)
        profile = await um.load(f"eval-{case['id']}")
        result["extracted"] = [p.text for p in profile.preferences]
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    calls = llm.calls[before:]
    if calls and calls[-1]["error"] and not result["error"]:
        result["error"] = calls[-1]["error"]
    gold, ext = gold_phrases, result["extracted"]
    hit_gold = [any(_match(g, e) for e in ext) for g in gold]
    correct_ext = [any(_match(g, e) for g in gold) for e in ext]
    fp = [e for e, ok in zip(ext, correct_ext) if not ok]
    result["gold_detail"] = [
        {"phrase": g, "category": c, "hit": bool(h)}
        for g, c, h in zip(gold, gold_cats, hit_gold)]
    sample_tokens = _tokens(case["conversation"]) | _tokens(" ".join(gold))
    result["hallucinations"] = [
        e for e in fp if not (_tokens(e) & sample_tokens)]
    result["should_not_hits"] = [
        s for s in case.get("should_not_extract", [])
        if any(_match(s, e) for e in ext)]
    result["matched_gold"] = [g for g, h in zip(gold, hit_gold) if h]
    result["missed_gold"] = [g for g, h in zip(gold, hit_gold) if not h]
    result["false_positives"] = fp
    result["precision"] = round(sum(correct_ext) / len(ext), 4) if ext else 0.0
    result["recall"] = round(sum(hit_gold) / len(gold), 4) if gold else 0.0
    result["seconds"] = round(time.time() - started, 2)
    result["tokens_input"] = sum(c["tokens_input"] or 0 for c in calls) or None
    result["tokens_output"] = sum(c["tokens_output"] or 0 for c in calls) or None
    return result


def _fetch_pricing(provider: str, model: str, base_url: str) -> dict | None:
    if provider != "magpie" or not base_url:
        return None
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + "/models", timeout=5) as r:
            rows = json.loads(r.read()).get("data", [])
        for row in rows:
            if row.get("id") == model:
                return row.get("pricing")
    except Exception:
        return None
    return None


def _rate(hits: int, total: int):
    return round(hits / total, 4) if total else None


def _summarize(compaction: list[dict], memory: list[dict]) -> dict:
    out: dict = {}
    if compaction:
        all_f = [f for c in compaction for f in c["facts"]]
        by_pos, by_type, by_pos_type = {}, {}, {}
        for pos in ("head", "middle", "tail"):
            fs = [f for f in all_f if f["position"] == pos]
            by_pos[pos] = {"hits": sum(f["hit"] for f in fs), "total": len(fs),
                           "recall": _rate(sum(f["hit"] for f in fs), len(fs))}
            by_pos_type[pos] = {}
            for t in sorted({f.get("type", "unknown") for f in fs}):
                tf = [f for f in fs if f.get("type", "unknown") == t]
                by_pos_type[pos][t] = {
                    "hits": sum(f["hit"] for f in tf), "total": len(tf),
                    "recall": _rate(sum(f["hit"] for f in tf), len(tf))}
        for t in sorted({f.get("type", "unknown") for f in all_f}):
            tf = [f for f in all_f if f.get("type", "unknown") == t]
            by_type[t] = {"hits": sum(f["hit"] for f in tf), "total": len(tf),
                          "recall": _rate(sum(f["hit"] for f in tf), len(tf))}
        passed = sum(1 for c in compaction
                     if c["compacted"] and c["facts"] and all(f["hit"] for f in c["facts"]))
        out["compaction"] = {
            "cases": len(compaction),
            "triggered": sum(c["compacted"] for c in compaction),
            "errored": sum(bool(c["error"]) for c in compaction),
            "case_pass": passed, "case_pass_rate": _rate(passed, len(compaction)),
            "by_position": by_pos, "by_type": by_type, "by_position_type": by_pos_type,
            "total": {"hits": sum(f["hit"] for f in all_f), "total": len(all_f),
                      "recall": _rate(sum(f["hit"] for f in all_f), len(all_f))},
            "seconds": round(sum(c["seconds"] for c in compaction), 2),
        }
    if memory:
        gold_n = sum(len(c["gold"]) for c in memory)
        gold_hit = sum(len(c["matched_gold"]) for c in memory)
        ext_n = sum(len(c["extracted"]) for c in memory)
        ext_ok = ext_n - sum(len(c["false_positives"]) for c in memory)
        prec, rec = _rate(ext_ok, ext_n) or 0.0, _rate(gold_hit, gold_n) or 0.0
        f1 = round(2 * prec * rec / (prec + rec), 4) if (prec + rec) else 0.0
        by_cat = {}
        for cat in sorted({g["category"] for c in memory for g in c.get("gold_detail", [])}):
            gd = [g for c in memory for g in c.get("gold_detail", [])
                  if g["category"] == cat]
            assigned = credited = 0
            for c in memory:
                detail = c.get("gold_detail", [])
                for e in c["extracted"]:
                    hit_cats = [d["category"] for d in detail if _match(d["phrase"], e)]
                    if hit_cats and hit_cats[0] == cat:
                        assigned += 1
                        credited += 1
            by_cat[cat] = {
                "gold_total": len(gd), "gold_hits": sum(g["hit"] for g in gd),
                "recall": _rate(sum(g["hit"] for g in gd), len(gd)),
                "precision_assigned": _rate(credited, assigned)}
        passed = sum(1 for c in memory
                     if not c["error"] and c["recall"] == 1.0 and c["precision"] == 1.0)
        out["memory"] = {
            "cases": len(memory),
            "errored": sum(bool(c["error"]) for c in memory),
            "precision": prec, "recall": rec, "f1": f1,
            "case_pass": passed, "case_pass_rate": _rate(passed, len(memory)),
            "by_category": by_cat,
            "extracted_total": ext_n, "gold_total": gold_n,
            "hallucinations": sum(len(c["hallucinations"]) for c in memory),
            "should_not_hits": sum(len(c["should_not_hits"]) for c in memory),
            "seconds": round(sum(c["seconds"] for c in memory), 2),
        }
    return out


def _select_cases(cases: list[dict], split: str, limit, sample, stratum) -> list[dict]:
    import hashlib

    pool = [c for c in cases if split == "all" or c.get("split", "dev") == split]
    if sample:
        groups: dict[str, list[dict]] = {}
        for c in pool:
            groups.setdefault(stratum(c), []).append(c)
        for g in groups.values():
            g.sort(key=lambda c: hashlib.sha256(
                f"sample:{c['id']}".encode()).hexdigest())
        picked, idx = [], {k: 0 for k in groups}
        keys = sorted(groups)
        while len(picked) < min(sample, len(pool)):
            progressed = False
            for k in keys:
                if len(picked) >= sample:
                    break
                if idx[k] < len(groups[k]):
                    picked.append(groups[k][idx[k]])
                    idx[k] += 1
                    progressed = True
            if not progressed:
                break
        return picked
    return pool[:limit] if limit else pool


def _write_report(out_dir: Path, payload: dict) -> tuple[Path, Path]:
    slug = re.sub(r"[^a-z0-9]+", "-", payload["model_spec"].lower()).strip("-")
    stamp = payload["date"]
    md_path = out_dir / f"{stamp}-{slug}.md"
    json_path = out_dir / f"{stamp}-{slug}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    s = payload["summary"]
    ds = payload.get("dataset") or {}
    lines = [
        f"# L1 semantic eval report — {payload['model_spec']}",
        "",
        f"- Dataset version: {ds.get('dataset_version', '(unknown)')}, seed={ds.get('seed')}, "
        f"compaction={ds.get('compaction', {}).get('total')}, "
        f"memory={ds.get('memory', {}).get('total')} (gen_data.py deterministic generation + manual seeds; "
        f"split rule: {ds.get('split_rule', 'n/a')})",
        f"- This run's split: split={payload.get('split')}, sample={payload.get('sample')}, "
        f"limit={payload.get('limit')} (stratified sampling round-robins by stratum: compaction=length_tier, "
        "memory=category)",
        f"- Date: {stamp}; run mode: manual local run (no GitHub Actions/nightly/PR gate)",
        f"- Model source: {payload['model_source']}; provider={payload['provider']} "
        f"base_url={payload['base_url'] or '(unknown)'}",
        f"- temperature: requested {payload['temperature_requested']} / actual "
        f"{payload['temperature_actual']} (dropped and recorded automatically when the provider rejects requests containing temperature)",
        f"- reasoning_effort (harness): {payload['reasoning_effort']}; "
        f"per-call total timeout: {payload['call_timeout_seconds']}s",
        f"- Routing: product aux (compaction/learning provider+model) = "
        f"{payload['aux_config']}; empty fields fall back to the main route via resolve_aux_route. "
        "This eval names the model under test explicitly (see model_source); no silent switching.",
        f"- compaction trigger: harness pins the context limit to {WINDOW_TOKENS} tokens "
        "(same as tests/test_compaction_pipeline_gate.py); product thresholds unchanged; at or above "
        "that window the real NovaCompactor.maybe_compact path runs and the model under test generates the summary.",
        "- memory path: real UserModel.update; caveat: that interface is a no-op without edits, "
        "so each case attaches an unrelated EditSignal(notes/status.txt draft->final) to trigger extraction.",
        "- Scoring: compaction matches normalized gold strings (lowercase, alphanumeric and spaces only) "
        "as substrings of the persisted summary; memory matches by content-word-set inclusion. "
        "Hallucination (approximate): an FP whose content words are disjoint from the case + gold word set "
        "(paraphrases can be misjudged; approximate only).",
        f"- pricing (/models snapshot): {payload['pricing']}; "
        f"estimated total cost USD: {payload['estimated_cost_usd']}",
        f"- Total time: {payload['total_seconds']}s; task errors: {payload['error_count']}",
        "",
    ]
    for kind in ("compaction", "memory"):
        rows = payload.get(kind) or []
        dev_n = (ds.get(kind, {}) or {}).get("dev")
        if rows and dev_n:
            avg = round(sum(r["seconds"] for r in rows) / len(rows), 1)
            est = round(avg * dev_n)
            lines.append(
                f"- Measured time ({kind}): avg {avg}s per case (n={len(rows)}), "
                f"estimated full dev ({dev_n} cases) ~{est}s ({est // 60} min); "
                f"estimated stratified sample of 36 ~{avg * 36:.0f}s")
    if payload.get("limit") and not payload.get("sample"):
        lines += ["- Note: smoke run (--limit), not a stratified sample subset; full-dev and stratified commands are in Reproduce at the end.",
                  ""]
    if payload["limit"]:
        lines += [f"> Note: smoke run with --limit {payload['limit']}, not the full 12+12.", ""]
    if "compaction" in s:
        c = s["compaction"]
        lines += ["## Compaction summary", "",
                  f"- triggered {c['triggered']}/{c['cases']}, errors {c['errored']}, "
                  f"total recall {c['total']['hits']}/{c['total']['total']} = {c['total']['recall']}",
                  f"- all-correct cases (FAIL_TO_PASS-style binary): {c['case_pass']}/{c['cases']} "
                  f"= {c['case_pass_rate']}",
                  f"- head {c['by_position']['head']}", f"- middle {c['by_position']['middle']}",
                  f"- tail {c['by_position']['tail']}",
                  "- Recall by type: " + "; ".join(
                      f"{t} {v['hits']}/{v['total']}={v['recall']}"
                      for t, v in c["by_type"].items()),
                  "- Recall by position x type: " + "; ".join(
                      f"{p}/{t} {v['hits']}/{v['total']}={v['recall']}"
                      for p, tm in c["by_position_type"].items()
                      for t, v in tm.items()),
                  "", "| case | compacted | recall | errors |",
                  "|---|---|---|---|"]
        for r in payload["compaction"]:
            lines.append(f"| {r['id']} | {r['compacted']} | {r['recall']} | "
                         f"{(r['error'] or '')[:120]} |")
        lines.append("")
    if "memory" in s:
        m = s["memory"]
        lines += ["## Memory summary", "",
                  f"- precision {m['precision']} recall {m['recall']} f1 {m['f1']} "
                  f"(extracted {m['extracted_total']}, gold {m['gold_total']}); "
                  f"all-correct binary: {m['case_pass']}/{m['cases']} = {m['case_pass_rate']}",
                  "- By category: " + "; ".join(
                      f"{k} recall={v['recall']} ({v['gold_hits']}/{v['gold_total']}) "
                      f"precision_assigned={v['precision_assigned']}"
                      for k, v in m["by_category"].items()),
                  f"- hallucinations (approximate) {m['hallucinations']}, should_not hits {m['should_not_hits']}, "
                  f"errored cases {m['errored']}", "",
                  "| case | precision | recall | extracted | error |", "|---|---|---|---|---|"]
        for r in payload["memory"]:
            lines.append(f"| {r['id']} | {r['precision']} | {r['recall']} | "
                         f"{'; '.join(r['extracted'])[:160]} | {(r['error'] or '')[:120]} |")
        lines.append("")
    lines += ["## Failures / missed cases", ""]
    any_fail = False
    for r in payload["compaction"]:
        missed = [f for f in r["facts"] if not f["hit"]]
        if missed or r["error"]:
            any_fail = True
            lines += [f"### {r['id']} missed: "
                      + ", ".join(f"{f['position']}:{f['value']}" for f in missed),
                      f"error: {r['error']}", "summary excerpt: " + r["summary_excerpt"][:1200], ""]
    for r in payload["memory"]:
        if r["missed_gold"] or r["false_positives"] or r["error"]:
            any_fail = True
            lines += [f"### {r['id']} missed={r['missed_gold']} fp={r['false_positives']} "
                      f"hallucination={r['hallucinations']}",
                      f"extracted: {r['extracted']}", f"error: {r['error']}", ""]
    if not any_fail:
        lines += ["No failing cases.", ""]
    lines += ["## Reproduce", "",
              "```bash", f".venv/bin/python scripts/eval/run_eval.py --model "
              f"{payload['model_spec']} --tasks {payload['tasks']} "
              f"--split {payload.get('split', 'dev')}"
              + (f" --sample {payload['sample']}" if payload.get("sample") else ""),
              "# Full dev: drop --sample/--limit; regenerate data: python scripts/eval/gen_data.py",
              "```", ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path


def _prepare_home(tmp: Path) -> None:
    real = Path.home() / ".nova"
    for name in ("config.json", "credentials.json", "models.json"):
        src = real / name
        if src.exists():
            shutil.copyfile(src, tmp / name)
    os.environ["NOVA_HOME"] = str(tmp)


async def _amain(args: argparse.Namespace, provider: str, model: str) -> dict:
    from nova.app.runtime import build_llm
    from nova.learning.user_model import UserModel
    from nova.settings import get_settings

    started = time.time()
    settings = get_settings()
    aux = {
        "compaction": [getattr(settings.compaction, "provider", ""),
                       getattr(settings.compaction, "model", "")],
        "learning": [getattr(settings.learning, "provider", ""),
                     getattr(settings.learning, "model", "")],
    }
    pcfg = settings.get_provider_config(provider)
    base_url = str(pcfg.options.get("base_url", "")).rstrip("/")
    has_key = bool(str(pcfg.options.get("api_key", "")).strip())
    llm = _EvalLLM(build_llm(provider=provider, model=model),
                   effort=args.reasoning_effort or None,
                   temperature=args.temperature,
                   call_timeout=args.call_timeout)
    pricing = _fetch_pricing(provider, model, base_url)
    limit = args.limit
    compaction, memory = [], []
    dataset_meta = None
    meta_path = DATA_DIR / "DATASET_META.json"
    if meta_path.exists():
        dataset_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if args.tasks in ("compaction", "all"):
        cases = _select_cases(_load_jsonl(DATA_DIR / "compaction_needles.jsonl"),
                              args.split, limit, args.sample,
                              lambda c: c.get("length_tier", "medium"))
        for case in cases:
            compaction.append(await _run_compaction_case(case, llm, provider, model))
            print(f"[compaction] {case['id']} done recall="
                  f"{compaction[-1]['recall']} err={compaction[-1]['error']}", flush=True)
    if args.tasks in ("memory", "all"):
        cases = _select_cases(_load_jsonl(DATA_DIR / "memory_cases.jsonl"),
                              args.split, limit, args.sample,
                              lambda c: c.get("category", "preference"))
        um = UserModel(db_path=str(Path(os.environ["NOVA_HOME"]) / "eval_user_model.db"),
                       llm=llm, model=model)
        try:
            for case in cases:
                memory.append(await _run_memory_case(case, um, llm))
                print(f"[memory] {case['id']} done P={memory[-1]['precision']} "
                      f"R={memory[-1]['recall']} err={memory[-1]['error']}", flush=True)
        finally:
            await um.close()
    summary = _summarize(compaction, memory)
    tin = sum(c["tokens_input"] or 0 for c in llm.calls)
    tout = sum(c["tokens_output"] or 0 for c in llm.calls)
    cost = None
    if pricing:
        try:
            cost = (round(tin * float(pricing.get("prompt", 0))
                          + tout * float(pricing.get("completion", 0)), 6))
        except (TypeError, ValueError):
            cost = None
    errors = sum(bool(c["error"]) for c in compaction + memory)
    return {
        "date": date.today().isoformat(),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "model_spec": f"{provider}:{model}",
        "model_source": args.model_source,
        "provider": provider, "model": model, "base_url": base_url,
        "provider_has_nonempty_key": has_key,
        "temperature_requested": args.temperature,
        "temperature_actual": llm.temperature_actual,
        "reasoning_effort": args.reasoning_effort or "(provider default)",
        "call_timeout_seconds": args.call_timeout,
        "aux_config": aux, "pricing": pricing, "estimated_cost_usd": cost,
        "tokens_input_total": tin or None, "tokens_output_total": tout or None,
        "llm_calls": llm.calls,
        "tasks": args.tasks, "limit": limit, "split": args.split,
        "sample": args.sample, "dataset": dataset_meta,
        "compaction": compaction, "memory": memory, "summary": summary,
        "error_count": errors,
        "total_seconds": round(time.time() - started, 2),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default=DEFAULT_MODEL_SPEC,
                    help="provider:model (default: user-directed magpie baseline)")
    ap.add_argument("--tasks", choices=["compaction", "memory", "all"], default="all")
    ap.add_argument("--out-dir", default=str(HERE / "results"))
    ap.add_argument("--limit", type=int, default=None, help="run only the first N cases per suite (after split filtering)")
    ap.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    ap.add_argument("--sample", type=int, default=None,
                    help="stratified sample: round-robin N cases per suite by stratum proportion (takes precedence over --limit)")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--reasoning-effort", default="low",
                    help="'low' passes explicitly on every call; empty string = omit (provider default)")
    ap.add_argument("--call-timeout", type=int, default=300)
    args = ap.parse_args()
    args.model_source = ("explicit --model" if "--model" in " ".join(sys.argv)
                         else "script default (user-directed magpie baseline)")
    provider, sep, model = args.model.partition(":")
    if not sep or not provider or not model:
        print("error: --model must be provider:model", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="nova-eval-home-") as td:
        _prepare_home(Path(td))
        try:
            payload = asyncio.run(_amain(args, provider, model))
        except Exception as exc:
            payload = {
                "date": date.today().isoformat(), "generated_at": "",
                "model_spec": args.model, "model_source": args.model_source,
                "provider": provider, "model": model, "base_url": "",
                "provider_has_nonempty_key": None,
                "temperature_requested": args.temperature,
                "temperature_actual": args.temperature,
                "reasoning_effort": args.reasoning_effort,
                "call_timeout_seconds": args.call_timeout,
                "aux_config": {}, "pricing": None, "estimated_cost_usd": None,
                "tokens_input_total": None, "tokens_output_total": None,
                "llm_calls": [], "tasks": args.tasks, "limit": args.limit,
                "split": args.split, "sample": args.sample, "dataset": None,
                "compaction": [], "memory": [], "summary": {},
                "error_count": 1, "total_seconds": 0,
                "fatal_error": f"{type(exc).__name__}: {exc}",
            }
            print(f"fatal: {payload['fatal_error']}", file=sys.stderr)
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        md_path, json_path = _write_report(out_dir, payload)
    print(f"report_md={md_path}")
    print(f"report_json={json_path}")
    print(f"summary={json.dumps(payload['summary'], ensure_ascii=False)}")
    print(f"errors={payload['error_count']} total_seconds={payload['total_seconds']}")
    return 1 if payload["error_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
