# L1 semantic eval report — magpie:auto/deepseek-v4.1-flash

- Dataset version: v1, seed=20261224, compaction=132, memory=132 (gen_data.py deterministic generation + manual seeds; split rule: sha256(id) order within stratum, first 20% holdout; manual seeds forced dev)
- This run's split: split=dev, sample=36, limit=None (stratified sampling round-robins by stratum: compaction=length_tier, memory=category)
- Date: 2026-12-26; run mode: manual local run (no GitHub Actions/nightly/PR gate)
- Model source: explicit --model; provider=magpie base_url=http://127.0.0.1:3425/v1
- temperature: requested 0.0 / actual 0.0 (dropped and recorded automatically when the provider rejects requests containing temperature)
- reasoning_effort (harness): low; per-call total timeout: 300s
- Routing: product aux (compaction/learning provider+model) = {'compaction': ['', ''], 'learning': ['', '']}; empty fields fall back to the main route via resolve_aux_route. This eval names the model under test explicitly (see model_source); no silent switching.
- compaction trigger: harness pins the context limit to 4000 tokens (same as tests/test_compaction_pipeline_gate.py); product thresholds unchanged; at or above that window the real NovaCompactor.maybe_compact path runs and the model under test generates the summary.
- memory path: real UserModel.update; caveat: that interface is a no-op without edits, so each case attaches an unrelated EditSignal(notes/status.txt draft->final) to trigger extraction.
- Scoring: compaction matches normalized gold strings (lowercase, alphanumeric and spaces only) as substrings of the persisted summary; memory matches by content-word-set inclusion. Hallucination (approximate): an FP whose content words are disjoint from the case + gold word set (paraphrases can be misjudged; approximate only).
- pricing (/models snapshot): None; estimated total cost USD: None
- Total time: 392.15s; task errors: 0

- Measured time (compaction): avg 9.3s per case (n=36), estimated full dev (108 cases) ~1004s (16 min); estimated stratified sample of 36 ~335s
- Measured time (memory): avg 1.6s per case (n=36), estimated full dev (108 cases) ~173s (2 min); estimated stratified sample of 36 ~58s
## Compaction summary

- triggered 36/36, errors 0, total recall 216/216 = 1.0
- all-correct cases (FAIL_TO_PASS-style binary): 36/36 = 1.0
- head {'hits': 72, 'total': 72, 'recall': 1.0}
- middle {'hits': 72, 'total': 72, 'recall': 1.0}
- tail {'hits': 72, 'total': 72, 'recall': 1.0}
- Recall by type: amount 28/28=1.0; date 28/28=1.0; device 30/30=1.0; email 29/29=1.0; error_code 29/29=1.0; person 21/21=1.0; region 27/27=1.0; version 24/24=1.0
- Recall by position x type: head/amount 7/7=1.0; head/date 7/7=1.0; head/device 9/9=1.0; head/email 12/12=1.0; head/error_code 9/9=1.0; head/person 8/8=1.0; head/region 12/12=1.0; head/version 8/8=1.0; middle/amount 15/15=1.0; middle/date 6/6=1.0; middle/device 8/8=1.0; middle/email 9/9=1.0; middle/error_code 12/12=1.0; middle/person 7/7=1.0; middle/region 8/8=1.0; middle/version 7/7=1.0; tail/amount 6/6=1.0; tail/date 15/15=1.0; tail/device 13/13=1.0; tail/email 8/8=1.0; tail/error_code 8/8=1.0; tail/person 6/6=1.0; tail/region 7/7=1.0; tail/version 9/9=1.0

| case | compacted | recall | errors |
|---|---|---|---|
| gen-cmp-104 | True | 1.0 |  |
| cmp-10 | True | 1.0 |  |
| gen-cmp-042 | True | 1.0 |  |
| gen-cmp-050 | True | 1.0 |  |
| cmp-01 | True | 1.0 |  |
| gen-cmp-039 | True | 1.0 |  |
| gen-cmp-110 | True | 1.0 |  |
| gen-cmp-100 | True | 1.0 |  |
| gen-cmp-108 | True | 1.0 |  |
| gen-cmp-101 | True | 1.0 |  |
| gen-cmp-058 | True | 1.0 |  |
| gen-cmp-057 | True | 1.0 |  |
| gen-cmp-062 | True | 1.0 |  |
| gen-cmp-025 | True | 1.0 |  |
| gen-cmp-030 | True | 1.0 |  |
| gen-cmp-023 | True | 1.0 |  |
| cmp-06 | True | 1.0 |  |
| gen-cmp-117 | True | 1.0 |  |
| gen-cmp-008 | True | 1.0 |  |
| gen-cmp-004 | True | 1.0 |  |
| gen-cmp-033 | True | 1.0 |  |
| gen-cmp-086 | True | 1.0 |  |
| gen-cmp-073 | True | 1.0 |  |
| gen-cmp-111 | True | 1.0 |  |
| gen-cmp-014 | True | 1.0 |  |
| cmp-04 | True | 1.0 |  |
| gen-cmp-051 | True | 1.0 |  |
| gen-cmp-002 | True | 1.0 |  |
| gen-cmp-079 | True | 1.0 |  |
| gen-cmp-036 | True | 1.0 |  |
| gen-cmp-005 | True | 1.0 |  |
| cmp-05 | True | 1.0 |  |
| gen-cmp-012 | True | 1.0 |  |
| gen-cmp-083 | True | 1.0 |  |
| cmp-02 | True | 1.0 |  |
| gen-cmp-018 | True | 1.0 |  |

## Memory summary

- precision 0.9032 recall 0.3889 f1 0.5437 (extracted 31, gold 72); all-correct binary: 9/36 = 0.25
- By category: context recall=0.0 (0/18) precision_assigned=None; decision recall=0.5 (9/18) precision_assigned=1.0; fact recall=0.1111 (2/18) precision_assigned=1.0; preference recall=0.9444 (17/18) precision_assigned=1.0
- hallucinations (approximate) 0, should_not hits 6, errored cases 0

| case | precision | recall | extracted | error |
|---|---|---|---|---|
| gen-mem-103 | 0.0 | 0.0 |  |  |
| gen-mem-109 | 0.5 | 0.5 | prefers trunk-based development; prefers archiving logs after 90 days |  |
| gen-mem-062 | 1.0 | 0.5 | Prefers editor font size 14 |  |
| gen-mem-084 | 1.0 | 1.0 | prefers concise step-by-step explanations; prefers pull requests under 200 changed lines |  |
| gen-mem-099 | 0.0 | 0.0 |  |  |
| gen-mem-017 | 1.0 | 1.0 | requires signed commits; prefers PostgreSQL for the store |  |
| gen-mem-026 | 0.0 | 0.0 |  |  |
| mem-04 | 1.0 | 0.5 | Prefers pnpm over npm for command-line work |  |
| gen-mem-027 | 0.0 | 0.0 |  |  |
| gen-mem-049 | 0.5 | 0.5 | prefers trunk-based development; prefers archiving logs after 90 days |  |
| gen-mem-086 | 1.0 | 0.5 | works 9 to 5 Pacific time |  |
| gen-mem-060 | 1.0 | 1.0 | runs ruff check before committing; prefers pytest over unittest for Python tests |  |
| gen-mem-015 | 0.0 | 0.0 |  |  |
| gen-mem-113 | 1.0 | 0.5 | pins dependencies with a lockfile |  |
| gen-mem-070 | 0.0 | 0.0 |  |  |
| gen-mem-112 | 1.0 | 1.0 | runs ruff format before every commit; uses pnpm instead of npm in this monorepo |  |
| gen-mem-023 | 0.0 | 0.0 |  |  |
| gen-mem-089 | 1.0 | 0.5 | prefers trunk-based development |  |
| gen-mem-090 | 0.0 | 0.0 |  |  |
| gen-mem-052 | 1.0 | 1.0 | prefers running ruff format before every commit; uses pnpm instead of npm in this monorepo |  |
| gen-mem-003 | 0.0 | 0.0 |  |  |
| gen-mem-101 | 0.0 | 0.0 |  |  |
| gen-mem-038 | 0.0 | 0.0 |  |  |
| mem-01 | 1.0 | 1.0 | Prefers pytest over unittest for this project; Always run the test suite before merging |  |
| gen-mem-051 | 0.0 | 0.0 |  |  |
| gen-mem-001 | 0.0 | 0.0 |  |  |
| gen-mem-054 | 0.0 | 0.0 |  |  |
| gen-mem-040 | 1.0 | 1.0 | prefers pytest over unittest for python tests; always runs ruff check before committing |  |
| gen-mem-075 | 0.0 | 0.0 |  |  |
| gen-mem-057 | 1.0 | 1.0 | requires signed commits; prefers PostgreSQL for the store |  |
| gen-mem-050 | 0.0 | 0.0 |  |  |
| gen-mem-024 | 1.0 | 1.0 | keeps pull requests under 200 changed lines; wants concise step-by-step explanations |  |
| gen-mem-087 | 0.0 | 0.0 |  |  |
| gen-mem-093 | 1.0 | 0.5 | prefers pinning dependencies with a lockfile |  |
| gen-mem-114 | 0.0 | 0.0 |  |  |
| gen-mem-068 | 0.6667 | 1.0 | prefers descriptive variable names, no one-letter names; prefers 4-space indentation; never uses tabs |  |

## Failures / missed cases

### gen-mem-103 missed=['demo for Friday', 'search quality project'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-109 missed=['archive logs after 90 days'] fp=['prefers archiving logs after 90 days'] hallucination=[]
extracted: ['prefers trunk-based development', 'prefers archiving logs after 90 days']
error: None

### gen-mem-062 missed=['Kubernetes'] fp=[] hallucination=[]
extracted: ['Prefers editor font size 14']
error: None

### gen-mem-099 missed=['Q3 planning doc', 'payments codebase'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-026 missed=['eu-west-3', '9 to 5 Pacific'] fp=[] hallucination=[]
extracted: []
error: None

### mem-04 missed=['not npm'] fp=[] hallucination=[]
extracted: ['Prefers pnpm over npm for command-line work']
error: None

### gen-mem-027 missed=['onboarding two new engineers', 'Atlas launch'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-049 missed=['archive logs after 90 days'] fp=['prefers archiving logs after 90 days'] hallucination=[]
extracted: ['prefers trunk-based development', 'prefers archiving logs after 90 days']
error: None

### gen-mem-086 missed=['eu-west-3'] fp=[] hallucination=[]
extracted: ['works 9 to 5 Pacific time']
error: None

### gen-mem-015 missed=['data pipelines', 'notifications service'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-113 missed=['shard the index by tenant'] fp=[] hallucination=[]
extracted: ['pins dependencies with a lockfile']
error: None

### gen-mem-070 missed=['Falcon', 'Snowflake'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-023 missed=['demo for Friday', 'search quality project'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-089 missed=['archive logs after 90 days'] fp=[] hallucination=[]
extracted: ['prefers trunk-based development']
error: None

### gen-mem-090 missed=['Falcon', 'Snowflake'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-003 missed=['demo for Friday', 'search quality project'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-101 missed=['Redis', 'weekly releases'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-038 missed=['Java 8', 'Portland office'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-051 missed=['March', 'mobile app'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-001 missed=['Redis', 'weekly releases'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-054 missed=['billing service', 'Tuesdays'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-075 missed=['data pipelines', 'notifications service'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-050 missed=['Falcon', 'Snowflake'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-087 missed=['onboarding two new engineers', 'Atlas launch'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-093 missed=['shard the index by tenant'] fp=[] hallucination=[]
extracted: ['prefers pinning dependencies with a lockfile']
error: None

### gen-mem-114 missed=['billing service', 'Tuesdays'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-068 missed=[] fp=['never uses tabs'] hallucination=[]
extracted: ['prefers descriptive variable names, no one-letter names', 'prefers 4-space indentation', 'never uses tabs']
error: None

## Reproduce

```bash
.venv/bin/python scripts/eval/run_eval.py --model magpie:auto/deepseek-v4.1-flash --tasks all --split dev --sample 36
# Full dev: drop --sample/--limit; regenerate data: python scripts/eval/gen_data.py
```
