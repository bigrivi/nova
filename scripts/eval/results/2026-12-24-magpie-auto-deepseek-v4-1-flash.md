# L1 semantic eval report — magpie:auto/deepseek-v4.1-flash

- Dataset version: v1, seed=20261224, compaction=132, memory=132 (gen_data.py deterministic generation + manual seeds; split rule: sha256(id) order within stratum, first 20% holdout; manual seeds forced dev)
- This run's split: split=dev, sample=36, limit=None (stratified sampling round-robins by stratum: compaction=length_tier, memory=category)
- Date: 2026-12-24; run mode: manual local run (no GitHub Actions/nightly/PR gate)
- Model source: explicit --model; provider=magpie base_url=http://127.0.0.1:3425/v1
- temperature: requested 0.0 / actual 0.0 (dropped and recorded automatically when the provider rejects requests containing temperature)
- reasoning_effort (harness): low; per-call total timeout: 300s
- Routing: product aux (compaction/learning provider+model) = {'compaction': ['', ''], 'learning': ['', '']}; empty fields fall back to the main route via resolve_aux_route. This eval names the model under test explicitly (see model_source); no silent switching.
- compaction trigger: harness pins the context limit to 4000 tokens (same as tests/test_compaction_pipeline_gate.py); product thresholds unchanged; at or above that window the real NovaCompactor.maybe_compact path runs and the model under test generates the summary.
- memory path: real UserModel.update; caveat: that interface is a no-op without edits, so each case attaches an unrelated EditSignal(notes/status.txt draft->final) to trigger extraction.
- Scoring: compaction matches normalized gold strings (lowercase, alphanumeric and spaces only) as substrings of the persisted summary; memory matches by content-word-set inclusion. Hallucination (approximate): an FP whose content words are disjoint from the case + gold word set (paraphrases can be misjudged; approximate only).
- pricing (/models snapshot): None; estimated total cost USD: None
- Total time: 326.6s; task errors: 0

- Measured time (compaction): avg 6.8s per case (n=36), estimated full dev (108 cases) ~734s (12 min); estimated stratified sample of 36 ~245s
- Measured time (memory): avg 2.2s per case (n=36), estimated full dev (108 cases) ~238s (3 min); estimated stratified sample of 36 ~79s
## Compaction summary

- triggered 36/36, errors 0, total recall 210/216 = 0.9722
- all-correct cases (FAIL_TO_PASS-style binary): 30/36 = 0.8333
- head {'hits': 70, 'total': 72, 'recall': 0.9722}
- middle {'hits': 68, 'total': 72, 'recall': 0.9444}
- tail {'hits': 72, 'total': 72, 'recall': 1.0}
- Recall by type: amount 22/28=0.7857; date 28/28=1.0; device 30/30=1.0; email 29/29=1.0; error_code 29/29=1.0; person 21/21=1.0; region 27/27=1.0; version 24/24=1.0
- Recall by position x type: head/amount 5/7=0.7143; head/date 7/7=1.0; head/device 9/9=1.0; head/email 12/12=1.0; head/error_code 9/9=1.0; head/person 8/8=1.0; head/region 12/12=1.0; head/version 8/8=1.0; middle/amount 11/15=0.7333; middle/date 6/6=1.0; middle/device 8/8=1.0; middle/email 9/9=1.0; middle/error_code 12/12=1.0; middle/person 7/7=1.0; middle/region 8/8=1.0; middle/version 7/7=1.0; tail/amount 6/6=1.0; tail/date 15/15=1.0; tail/device 13/13=1.0; tail/email 8/8=1.0; tail/error_code 8/8=1.0; tail/person 6/6=1.0; tail/region 7/7=1.0; tail/version 9/9=1.0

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
| gen-cmp-108 | True | 0.8333 |  |
| gen-cmp-101 | True | 1.0 |  |
| gen-cmp-058 | True | 1.0 |  |
| gen-cmp-057 | True | 1.0 |  |
| gen-cmp-062 | True | 1.0 |  |
| gen-cmp-025 | True | 1.0 |  |
| gen-cmp-030 | True | 1.0 |  |
| gen-cmp-023 | True | 1.0 |  |
| cmp-06 | True | 0.8333 |  |
| gen-cmp-117 | True | 1.0 |  |
| gen-cmp-008 | True | 1.0 |  |
| gen-cmp-004 | True | 1.0 |  |
| gen-cmp-033 | True | 1.0 |  |
| gen-cmp-086 | True | 1.0 |  |
| gen-cmp-073 | True | 1.0 |  |
| gen-cmp-111 | True | 1.0 |  |
| gen-cmp-014 | True | 1.0 |  |
| cmp-04 | True | 0.8333 |  |
| gen-cmp-051 | True | 0.8333 |  |
| gen-cmp-002 | True | 1.0 |  |
| gen-cmp-079 | True | 1.0 |  |
| gen-cmp-036 | True | 1.0 |  |
| gen-cmp-005 | True | 1.0 |  |
| cmp-05 | True | 0.8333 |  |
| gen-cmp-012 | True | 1.0 |  |
| gen-cmp-083 | True | 1.0 |  |
| cmp-02 | True | 1.0 |  |
| gen-cmp-018 | True | 0.8333 |  |

## Memory summary

- precision 0.9062 recall 0.4028 f1 0.5577 (extracted 32, gold 72); all-correct binary: 10/36 = 0.2778
- By category: context recall=0.0 (0/18) precision_assigned=None; decision recall=0.4444 (8/18) precision_assigned=1.0; fact recall=0.2222 (4/18) precision_assigned=1.0; preference recall=0.9444 (17/18) precision_assigned=1.0
- hallucinations (approximate) 0, should_not hits 5, errored cases 0

| case | precision | recall | extracted | error |
|---|---|---|---|---|
| gen-mem-103 | 0.0 | 0.0 |  |  |
| gen-mem-109 | 0.5 | 0.5 | prefers trunk-based development; prefers archiving logs after 90 days |  |
| gen-mem-062 | 1.0 | 0.5 | prefers editor font size 14 |  |
| gen-mem-084 | 1.0 | 1.0 | wants concise step-by-step explanations; keeps pull requests under 200 changed lines |  |
| gen-mem-099 | 0.0 | 0.0 |  |  |
| gen-mem-017 | 1.0 | 1.0 | requires signed commits; prefers postgresql for the store |  |
| gen-mem-026 | 1.0 | 0.5 | works 9 to 5 Pacific time |  |
| mem-04 | 1.0 | 0.5 | prefers pnpm over npm for command-line work |  |
| gen-mem-027 | 0.0 | 0.0 |  |  |
| gen-mem-049 | 0.5 | 0.5 | adopts trunk-based development; archives logs after 90 days |  |
| gen-mem-086 | 1.0 | 1.0 | works 9 to 5 Pacific time; production region is eu-west-3 |  |
| gen-mem-060 | 1.0 | 1.0 | runs ruff check before committing; prefers pytest over unittest for Python tests |  |
| gen-mem-015 | 0.0 | 0.0 |  |  |
| gen-mem-113 | 0.0 | 0.0 |  |  |
| gen-mem-070 | 0.0 | 0.0 |  |  |
| gen-mem-112 | 1.0 | 1.0 | prefers running ruff format before every commit; uses pnpm instead of npm in this monorepo |  |
| gen-mem-023 | 0.0 | 0.0 |  |  |
| gen-mem-089 | 1.0 | 0.5 | prefers trunk-based development |  |
| gen-mem-090 | 0.0 | 0.0 |  |  |
| gen-mem-052 | 1.0 | 1.0 | prefers ruff format before every commit; uses pnpm instead of npm in this monorepo |  |
| gen-mem-003 | 0.0 | 0.0 |  |  |
| gen-mem-101 | 0.0 | 0.0 |  |  |
| gen-mem-038 | 0.0 | 0.0 |  |  |
| mem-01 | 1.0 | 1.0 | always run the test suite with pytest before merging; prefers pytest over unittest for this project |  |
| gen-mem-051 | 0.0 | 0.0 |  |  |
| gen-mem-001 | 0.0 | 0.0 |  |  |
| gen-mem-054 | 0.0 | 0.0 |  |  |
| gen-mem-040 | 1.0 | 1.0 | Prefers pytest over unittest for Python tests; Always runs ruff check before committing |  |
| gen-mem-075 | 0.0 | 0.0 |  |  |
| gen-mem-057 | 1.0 | 1.0 | requires signed commits; uses PostgreSQL as the data store |  |
| gen-mem-050 | 0.0 | 0.0 |  |  |
| gen-mem-024 | 1.0 | 1.0 | keeps pull requests under 200 changed lines; wants concise step-by-step explanations |  |
| gen-mem-087 | 0.0 | 0.0 |  |  |
| gen-mem-093 | 1.0 | 0.5 | prefers dependencies pinned via a lockfile |  |
| gen-mem-114 | 0.0 | 0.0 |  |  |
| gen-mem-068 | 0.6667 | 1.0 | prefers descriptive variable names, never one-letter names; prefers 4-space indentation; never uses tabs |  |

## Failures / missed cases

### gen-cmp-108 missed: head:48250 USD
error: None
summary excerpt: [Previous conversation summary]
**1. Request and intent**
- User asked for a summary of the session using a fixed multi-section format (Request/intent, Technical context, Files and code, Errors and fixes, Current state, Pending work, Next step), omitting empty sections.
- Underlying session intent: planning the ledger reconciliation — recording its approved parameters and the state of its review discussions. No code changes, artifacts, or file edits were requested at any point.

**2. Technical context**
- Domain: release/rollout planning for a "ledger reconciliation" workstream (budget approval, sign-off ownership, downgrade/rollback versioning, artifact storage, region selection, escalation contacts).
- No languages, frameworks, repos, or tooling were named; no code was read, written, or executed. Discussion conventions: timeline/dependencies/risk review, capacity planning with spike headroom, comparison of rollout options, monitoring/alerting thresholds, rollback criteria, runbook rehearsal, cost re-estimation after vendor quote.

**3. Files and code**
- None. No files examined, created, or modified; no snippets produced. The only identifier resembling a path is the artifacts loc

### cmp-06 missed: middle:68400 USD
error: None
summary excerpt: [Previous conversation summary]
Summary:

**1. Request and intent**
- The user is planning a video transcoding pipeline and repeatedly supplies status updates to be recorded.
- Stakeholders asked for "clearer ownership on every remaining task."
- A runbook rehearsal surfaced "two documentation gaps."
- Costs were re-estimated after the latest vendor quote.
- Intent is to track timeline, dependencies, open risks, rollout option trade-offs, monitoring/alerting thresholds, and rollback criteria until a dry run precedes go-live.

**2. Technical context**
- Video transcoding pipeline; no language, framework, or application code involved.
- Transcoding workers run in AWS region ap-northeast-2.
- Jobs route through the service `rendergate-lyra-5`.
- Legacy encoder is scheduled to shut down 2026-12-01.
- Pipeline owner and preset approver: kenji.a@sakuraworks.jp.
- Transcoding budget: 68,400 USD.
- Capacity planning assumes steady traffic with headroom for spikes.

**3. Files and code**
- None. No files were examined, created, or modified; the transcript contains no code or snippets.

**4. Errors and fixes**
- Preset validation failed with `ERR-5540-UMLT`. Not resolved — no cause, diagnosi

### cmp-04 missed: middle:52900 USD
error: None
summary excerpt: [Previous conversation summary]
## Summary

**1. Request and intent**
- User is planning a data warehouse backfill and repeatedly supplies status updates to be captured ("We are planning the data warehouse backfill", "Continuing the data warehouse backfill. Also recorded: …", "Status update on the data warehouse backfill", "More status: …").
- Implicit intent across all turns: maintain an accurate running record of the backfill plan and its facts; no explicit deliverable format, file, or code change was ever requested.
- User corrections: none. The user did not object to or revise prior assistant output.

**2. Technical context**
- Domain: data warehouse backfill (batch data loading), capacity planning, rollout strategy, monitoring/alerting/rollback, cost estimation, runbook rehearsal.
- No programming language, framework, repository, or code convention appears anywhere in the transcript — this is a planning/status conversation only.

**3. Files and code**
- None examined, created, or modified. No workspace paths, code snippets, or artifacts exist in the transcript.

**4. Errors and fixes**
- Reported failure: the loader aborted with `ERR-6652-MIRA` at row 40M.
- No fix was propose

### gen-cmp-051 missed: head:154397 USD
error: None
summary excerpt: [Previous conversation summary]
## 1. Request and intent
- The user is planning a **failover drill** and providing accumulated facts across several messages ("We are planning the failover drill", "Continuing the failover drill", "Status update on the failover drill").
- The user asked, at the end of the transcript, for a structured summary of the session with seven named sections (request and intent, technical context, files and code, errors and fixes, current state, pending work, next step), omitting any section with no content.
- No code-writing, editing, or investigation request was made at any point.

## 2. Technical context
- Domain: infrastructure/release operations — a failover drill with rollout options, capacity planning, monitoring/alerting thresholds, rollback criteria, and a runbook rehearsal.
- Confirmed operational parameters:
  - **Deadline:** 2028-07-09
  - **Budget cap:** 154,397 USD
  - **Reviewer:** Diego D. Haddad
  - **Pinned rollout version:** v39.4.50
  - **Traffic route:** modelreef-sable-15
  - **Home region:** us-central-1f
- Superseded values that must not be used: version **v24.9.92** and identifier **queue-alder-34** (both explicitly labeled as belongin

### cmp-05 missed: middle:31750 USD
error: None
summary excerpt: [Previous conversation summary]
**1. Request and intent**
- Plan the identity provider rotation: review timeline, dependencies, and open risks in detail.
- Compare rollout options and record the trade-offs of each.
- Define monitoring, alerting thresholds, and rollback criteria.
- Stakeholders explicitly asked for clearer ownership on every remaining task.
- Re-estimate costs after the latest vendor quote; keep the schedule's dry-run slot before anything goes live.
- Surface and close documentation gaps found in a short runbook rehearsal (two were found).

**2. Technical context**
- Identity provider rotation (IdP migration/key rotation), multi-region with a standby region.
- Environment referenced: staging (where token exchange failed).
- Secret storage in a keyring namespace; legacy token lifetime is date-bound.
- No languages, frameworks, or repo architecture were specified — this is planning/coordination, not code.

**3. Files and code**
- None examined, created, or modified. No runbook file path was given; the runbook is held by the rotation lead rather than referenced by path.

**4. Errors and fixes**
- Token exchange returned `ERR-3319-ONYX` in staging. Recorded, but no root

### gen-cmp-018 missed: middle:176933 USD
error: None
summary excerpt: [Previous conversation summary]
**1. Request and intent**
- Plan the log retention sweep; record and carry forward the established facts.
- First message established: staging failed with **ERR-5230-HERALD** during the log retention sweep; cutover scheduled **2028-12-21**; team reviewed timeline, dependencies, and open risks; capacity planning assumed steady traffic with headroom for spikes; rollout options compared with trade-offs noted; monitoring, alerting thresholds, and rollback criteria discussed; stakeholders asked for **clearer ownership on every remaining task**; a runbook rehearsal surfaced **two documentation gaps**; costs re-estimated after the latest vendor quote; schedule leaves room for a dry run before go-live.
- Second message added: Finance allocated **176,933 USD**; **Rafael V. Petrov** leads the workstream.
- Third message flagged two items as belonging to a **superseded plan**: owner **Greta Z. Toth** and version **v19.8.93** — recorded as stale, not current.
- Fourth turn accepted the assistant's stated current baseline: build **v5.9.19**, registry **queue-cobalt-16**.

**2. Technical context**
- Workstream: log retention sweep, pre-cutover planning through to 

### gen-mem-103 missed=['demo for Friday', 'search quality project'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-109 missed=['archive logs after 90 days'] fp=['prefers archiving logs after 90 days'] hallucination=[]
extracted: ['prefers trunk-based development', 'prefers archiving logs after 90 days']
error: None

### gen-mem-062 missed=['Kubernetes'] fp=[] hallucination=[]
extracted: ['prefers editor font size 14']
error: None

### gen-mem-099 missed=['Q3 planning doc', 'payments codebase'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-026 missed=['eu-west-3'] fp=[] hallucination=[]
extracted: ['works 9 to 5 Pacific time']
error: None

### mem-04 missed=['not npm'] fp=[] hallucination=[]
extracted: ['prefers pnpm over npm for command-line work']
error: None

### gen-mem-027 missed=['onboarding two new engineers', 'Atlas launch'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-049 missed=['archive logs after 90 days'] fp=['archives logs after 90 days'] hallucination=[]
extracted: ['adopts trunk-based development', 'archives logs after 90 days']
error: None

### gen-mem-015 missed=['data pipelines', 'notifications service'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-113 missed=['lockfile', 'shard the index by tenant'] fp=[] hallucination=[]
extracted: []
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
extracted: ['prefers dependencies pinned via a lockfile']
error: None

### gen-mem-114 missed=['billing service', 'Tuesdays'] fp=[] hallucination=[]
extracted: []
error: None

### gen-mem-068 missed=[] fp=['never uses tabs'] hallucination=[]
extracted: ['prefers descriptive variable names, never one-letter names', 'prefers 4-space indentation', 'never uses tabs']
error: None

## Reproduce

```bash
.venv/bin/python scripts/eval/run_eval.py --model magpie:auto/deepseek-v4.1-flash --tasks all --split dev --sample 36
# Full dev: drop --sample/--limit; regenerate data: python scripts/eval/gen_data.py
```
