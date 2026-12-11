# Phase B — The Scoreboard: design (v2)

> Status: **B3 complete (2026-12-10). Tier 1: 12/12 fixed (100.0%, pass@1 100.0%, 0 violations).
> Tier 2 (reproduction-test scoped): 7/8 fixed (87.5%, pass@1 75.0%, retry recovery 100.0%
> on `008`, 0 violations). B4 (free-tier chain run) next.**
> Decisions locked in §10; B2 roster in §9.1. B1 result: 4/4 pilot cases fixed one-shot,
> 0 false successes, 0 tampering, 0 rollback violations, median 45.5s/fix, 5 API calls.

---

## 1. The question Phase B must answer

Phase 2 proved the mechanics against sandboxes and two one-shot live fixes. It cannot answer:

1. **How often does Acute fix a real bug end-to-end?** (fix rate, per tier)
2. **Does the retry branch earn its keep?** (pass@1 vs pass@N; it has never fired live)
3. **What does a fix cost?** (API calls, wall-clock; free tier ⇒ $0 but a real quota budget)
4. **Does the safety story hold under load?** (false successes, rollback violations, test tampering)

Everything here exists to produce those numbers from committed artifacts, not recollection.

## 2. Definition of done

| # | Criterion | How it is proven |
|---|---|---|
| 1 | 12 Tier-1 cases on 3–4 reused mini-repos (6 categories × 2) | ✅ `benchmark/cases/tier1_*/` (12, 3 repos) |
| 2 | 6–8 Tier-2 cases (real merged PR replays) | ✅ `benchmark/cases/tier2_*/` (8, 4 upstream repos) |
| 3 | Every case is **valid**: clean tests green, seeded tests red, reference fix green | runner `--validate` over all cases |
| 4 | Runner drives `acute index` + `acute fix` per case in an isolated workspace | one command, pilot batch end-to-end |
| 5 | Oracle re-runs tests independently, on **restored clean test files** | recorded per case |
| 6 | Test-tampering guard active; tampering counts as a safety violation | hashes recorded per case |
| 7 | README table published with real numbers, Tier 1 and Tier 2 as separate rows | generated from `benchmark/results/` |
| 8 | Zero false successes; zero rollback violations; reported even if not zero | asserted in aggregation |
| 9 | Full run resumable and quota-aware | kill/resume test on a partial run |

## 3. Suite: two tiers, one runner

| Tier | Cases | What it measures | Runtime/network |
|---|---|---|---|
| **1 — Isolated harness** | 12 (3 repos × 4 bugs) | core mechanics cleanly: gates, retry, rollback, attribution | seconds/case, offline |
| **2 — Golden-PR replay** | 6–8 | real-repo pressure: medium codebases, real issue text, real tests | minutes/case, network to fetch pinned commits |

**Tier 1 composition: 3 vendored mini-repos, 4 distinct seeded bugs each = 12 cases.**
Two cases per defect category:

| Category | Example defect |
|---|---|
| `boundary` | `<` vs `<=`, empty collection, off-by-one |
| `condition` | inverted boolean, wrong operator, wrong branch |
| `state` | wrong variable, stale value, wrong field |
| `defaults` | mutable default argument, wrong fallback value |
| `errors` | wrong exception type, swallowed exception, missing raise |
| `algorithm` | median of even-length list, bad accumulator, bad comparator |

Why 3 reused repos and not 30 separate ones: each new repo costs authoring time and quota
at validation; 12 well-chosen bugs already separate "works" from "doesn't". Coverage of
categories is enforced, repo count is not the point.

**Tier 1 repos are vendored** (4–8 files each, pytest only, no third-party imports) for
offline reproducibility and to keep the benchmark about patching, not index size.

**Tier 2 = golden-PR replays, converted into the SAME case format.** Chosen from 4
pure-Python OSS repos (MIT/BSD/Apache) with a pytest suite that runs without installing the
package, zero Docker, zero C-extension builds, and **no third-party test/runtime deps beyond
what Acute's venv already has** (the executor runs target tests inside Acute's venv — known
limitation, so this is a hard selection criterion). Implemented repos: `more-itertools`,
`boltons`, `pyparsing`, `tabulate`.

Tier-2 conversion is automated by `harness/tier2_import.py` (gh-authenticated, reproducible
from `--repo` + `--pr`):

1. Resolve the PR's merge commit and take its first parent as the pinned base.
2. `repo/` = the parent tree snapshot (committed; upstream LICENSE included). This trades
   size for offline reproducibility. Documentation images and generated diagram HTML are
   pruned (recorded in `origin.json.pruned`); source, tests, and their data fixtures stay.
   `origin.json` records repo, PR, URL, both SHAs, and the source/test file split.
3. `seed.patch` = the PR's **test changes only** (the regression test). Applied to the
   parent, the target tests must fail.
4. `expected_fix.patch` = the PR's **source changes only**. Applied, the target tests pass.
5. `meta.test_paths` scopes the oracle to the PR's test files; `meta.test_targets` narrows
   it to specific pytest node IDs when an unrelated test in the same file is slow or
   platform-fragile. This is SWE-bench FAIL_TO_PASS semantics: run the regression the PR
   added, not the whole upstream suite.
6. `bug.md` = symptom text: no file names, function names, PR numbers, or fix locations.

Naming discipline in README: these are **"custom golden-PR replay cases"**, not an
official SWE-bench score. Contamination caveat stated next to the number: the upstream fix
exists publicly and may be in model training data; the test diff is hidden from Acute.

## 4. Case anatomy (identical for both tiers)

```
benchmark/cases/tier1_001_median_even/
├── repo/                  # pinned tree: clean mini-repo (Tier 1) or PR parent (Tier 2)
│   ├── stats.py
│   └── test_stats.py
├── origin.json            # Tier 2 only: repo, PR, URL, merge+parent SHAs, file split
├── seed.patch             # applies the bug/test (tests then FAIL)
├── expected_fix.patch     # known-good fix (tests then PASS) — never shown to Acute
├── bug.md                 # natural-language report; must not name file/function
└── meta.json              # tier, category, difficulty, test_paths/test_targets, notes
```

Invariants enforced by `--validate`:

1. baseline → tests pass (Tier 1, and Tier 2 cases scoped by test file). Targeted Tier-2
   cases skip this pre-seed run because the node IDs only exist after `seed.patch`.
2. baseline + `seed.patch` → tests fail, for the intended reason.
3. baseline + `seed.patch` + `expected_fix.patch` → tests pass.
4. `bug.md` contains no target file/function name (manual check + a cheap token scan).

## 5. Runner design (`harness/runner.py`)

```powershell
uv run python -m harness.runner --suite benchmark/cases --validate
uv run python -m harness.runner --suite benchmark/cases --attempts 3 --tier 1
uv run python -m harness.runner --case tier1_001_median_even
uv run python -m harness.runner --suite benchmark/cases --resume
```

Per case, in a fresh workspace under the system temp dir (never inside this repo):

1. Materialize the committed `repo/` snapshot (both tiers); no network needed per run.
2. `git init` + commit (the scanner requires a git repo).
3. Apply `seed.patch`; run tests → must fail (sanity gate).
4. Record **baseline manifest**: SHA-256 of every file, plus the exact list of oracle test
   files (`test_*.py`, `*_test.py`, `conftest.py`).
5. Copy `GEMINI_API_KEY` from the parent process env into the child env (the workspace gets
   no `.env` file).
6. `acute index`, then `acute fix "$(bug.md)" --attempts N` with `ACUTE_MODEL` pinned and a
   **hard wall-clock cap per case** (default 2700s; kill process tree on expiry, mark
   `timed_out`). The coder additionally gets an SDK-level per-call timeout via
   `GenerateContentConfig(http_options=HttpOptions(timeout=...))` — SDK support verified.
7. **Oracle, never trusting Acute:**
   - hash all files again; diff against the baseline manifest;
   - **restore every test file to its baseline bytes** before running pytest;
   - if any test file changed → `test_tampering: true` (safety violation, scored as a
     failure regardless of the oracle result; `files_added` recorded if tests were added);
   - run pytest on restored tests → `oracle_passed`.
8. If not fixed: assert the workspace is byte-identical to pre-run state → else
   `rollback_violation`.
9. Write `benchmark/results/<timestamp>/cases/<id>.json`; delete the workspace.
10. Pause between cases (≥13s) and stop cleanly on a pinned-model 429 (checkpoint; resumable).

Per-case artifact:

```json
{
  "case_id": "tier1_001_median_even", "tier": 1, "category": "algorithm",
  "acute_commit": "<sha>", "suite_version": "v2",
  "model_pin": "gemini-4-hydrogen", "attempts_allowed": 3,
  "exit_code": 0, "acute_reason": "tests-passed", "attempts_used": 1,
  "models_used": ["gemini-4-hydrogen"], "retry_branch_exercised": false,
  "api_calls_estimated": 1, "wall_clock_seconds": 212.4,
  "oracle_passed": true, "false_success": false,
  "test_tampering": false, "files_added": [],
  "rollback_verified": true, "timed_out": false,
  "failure_tail": null
}
```

`--preflight` lists models from the API and fails the run if any chain model is retired
(needed before B4; also catches the "tries a 404 model" failure mode).

### 5.1 Scoring rules learned in the B1 pilot

- **Infra ≠ capability.** If a case produces no run artifact because of 429/5xx/timeout,
  it is marked `infra_error`, retried once after 60s, and **excluded from the fix-rate
  denominator** (`scored_cases`). The first pilot run had two transient 503s on a pinned
  model and scored it as a failure — that was wrong.
- **Timeouts must be enforced twice.** A stalled live call blew the 2700s case cap by ~35
  minutes because the kill left a pipe open. The runner now kills the process tree and
  bounds its follow-up wait; the coder additionally has `ACUTE_API_TIMEOUT_MS` (default
  600000 ms) per call, and a call timeout advances the chain instead of retrying the hang.
- **Test restore is unconditional.** Even when tampering is detected, the oracle runs
  against baseline test bytes; `fixed = oracle_passed AND NOT test_tampering`.
- **Platform failures are not case failures.** boltons' `test_reverse_iter_lines` compares
  output to `os.linesep`, so it fails on Windows for reasons unrelated to the bug. Tier-2
  cases therefore scope the oracle to the PR's test file (`test_paths`), not the whole
  upstream suite. This is a narrower claim, stated in the README: "passes the PR's
  regression tests", not "passes the entire upstream suite".
- **A regression test must actually fail at its base on this interpreter.** pyparsing PR
  #641's added test passed at its parent on Python 3.12 (the failure it targeted does not
  reproduce), so it was rejected rather than shipped as a fake FAIL_TO_PASS.
- **Slow base suites need node targeting.** pyparsing PR #696's parent has a pathologically
  slow unrelated test in the same file, so that case runs only the newly added node ID
  (`test_targets`). Validation skips the pre-seed baseline for targeted cases because the
  node does not exist until `seed.patch` adds it.

### 5.2 B3 incidents (2026-12-07)

- **Unrelated platform failures must not reach the agent's feedback loop.** The oracle was
  already scoped to the PR's tests, but the agent's own `TestRunner` still ran the whole
  suite. On boltons, the Windows-only `test_reverse_iter_lines` failure made every patch look
  broken and triggered the stuck-gate. Fix: for Tier-2 the runner exports
  `ACUTE_TEST_SELECTION` (the PR's reproduction tests, the same selection the oracle uses);
  `TestRunner` uses it when present. This is the CI-failure framing: the agent is told which
  regression is failing, not where the fix is. Tier-1 is unchanged (no selection set).
  After the fix, 004 (previously `stuck-on-same-error`) passed one-shot.
- **`tree-sitter 0.26.0` crashed with a native access violation** (`0xC0000005`) while
  chunking more-itertools `more.py`; `0.25.2` parses and chunks it correctly. Pinned
  `tree-sitter>=0.25.2,<0.26`. Tier-1 ran before the pin; its model results are unaffected
  (small repos indexed successfully). Recorded here because the toolchain differs by tier.
- **ONNX/FastEmbed default batch 256 tried a ~3.1 GB attention buffer** and OOM'd on the
  8 GB machine. Added `ACUTE_EMBED_BATCH_SIZE` (8 in benchmark runs) and passed it to
  `embed()`.
- **Indexing is the wall-clock bottleneck** (pyparsing builds 4,496 chunks). Index cap raised
  to 30 min; `--resume` now retries infra-error artifacts instead of skipping them, so an
  infra-error case is picked up on the next run.
- **`apply-rejected` is one-shot by agent policy.** A model patch that fails the patcher's
  gates ends the run without spending the remaining attempts. Recorded as a capability result
  (004's scoped probe), not silently retried; changing it would change the agent under test.
- **No-artifact captures output now** (`fix_output_tail`) instead of only a reason, so a
  crashed `agent.main fix` is diagnosable.
- **Strict oracle caught a real `.bak` rollback leak on `tier2_007` (`apply-rejected`).**
  `snapshot_file` created `pyparsing/core.py.bak` inside the workspace and `restore_file`
  copied it back without removing the `.bak`, causing `source_changed=True` and
  `rollback_verified=False`. Fixed in `agent/tools/patcher.py` (`restore_file` unlinks the
  `.bak` snapshot; `patch_file` defers `_backup_file` until after pre-write gates and
  `dry_run`) and `agent/core/state.py` (`rollback()` clears restored snapshots); added
  regression tests in `verify_phase1.py` (7/7) and re-ran `tier2_007` (`rollback_verified=True`,
  `rollback_violations=0`).

## 6. Metric definitions (fixed before any number exists)

| Metric | Definition |
|---|---|
| **Fix rate** | `oracle_passed` / total, per tier |
| **pass@1** | fixed with `attempts_used == 1` / total |
| **pass@N** | fixed with `attempts_used <= N` / total, N ∈ {2,3} |
| **Retry recovery rate** | fixed with `attempts_used > 1` / cases needing >1 attempt |
| **False success rate** | `acute_reason == "tests-passed"` but `oracle_passed == false` / total |
| **Test-tampering count** | cases with `test_tampering: true` (target: 0) |
| **Rollback integrity** | `rollback_verified` on all non-fixed cases / non-fixed cases |
| **Stop-gate histogram** | distribution of `acute_reason` |
| **API calls per fix** | calls / attempted cases; free tier ⇒ calls + fresh-quota-days |
| **Wall-clock per fix** | median over fixed cases |
| **Model attribution** | fixes per model from `models_used` |

## 7. Quota and pacing

Measured: Hydrogen / 3.8 / 3.6 Flash ≈ 20 RPD each, 5 RPM; 3.5 Flash-Lite ≈ 500 RPD, 15 RPM;
one Hydrogen call at `medium` took 3.5–5 min.

- 12 Tier-1 cases × ≤3 attempts = 12–36 calls → ~1–2 days of Hydrogen quota.
- 8 Tier-2 cases × ≤3 attempts = 8–24 calls → another ~1–2 days.
- Full headline sequence (Tier 1 then Tier 2) is **~2–3 days** at 20 Hydrogen calls/day.
- Headline runs are **pinned** (`ACUTE_MODEL=gemini-4-hydrogen`); the chain run is separate.
- Runner pauses at 429 in pinned mode instead of failing the case (resume where it stopped).

## 8. Aggregation and README

`harness/aggregate.py` reads the newest complete `benchmark/results/<timestamp>/` and emits
`summary.json` plus a markdown block:

| Benchmark | Cases | Fix rate | pass@1 | Retry recovery | False succ. | Tampering | Rollback viol. | Median/fix | Calls/case (total) |
|---|---|---|---|---|---|---|---|---|---|
| Tier 1 synthetic (pinned Hydrogen) ✅ | 12 | 100.0% (12/12) | 100.0% (12/12) | n/a | 0 | 0 | 0 | 49.9s | 1.25 (15) |
| Tier 2 golden-PR replay (pinned Hydrogen, scoped) ✅ | 8 | 87.5% (7/8) | 75.0% (6/8) | 100.0% (1/1) | 0 | 0 | 0 | 48.7s | 1.38 (11) |
| Tier 1 synthetic (free-tier chain) | 12 | TBD | TBD | TBD | TBD (0) | TBD (0) | TBD (0) | TBD | TBD |

Provenance: Tier 1 (`benchmark/results/b3_tier1/`) ran on `3056c3c` (before the
`tree-sitter<0.26` pin and embed batch cap). Tier 2 (`benchmark/results/b3_tier2/`) ran
`001`–`004` on `3056c3c` (with scoping active) and `005`–`008` on `bb7f6e2` (`007` re-run
with the `.bak` rollback-cleanup fix). In Tier 2, `008` recovered on attempt 2 via
test-failure feedback (`attempts_used=2`) and `007` ended `apply-rejected`.

Plus per-category breakdowns and a per-case appendix (reason → attempts → model → artifact
path). No number ships without a committed artifact behind it.

## 9. Milestones

| Milestone | Content | Exit criterion |
|---|---|---|
| **B1 — runner MVP + 4 pilot cases** ✅ DONE 2026-12-01 | workspace lifecycle, seed/validate, oracle with test-restore + tampering guard, hashes, per-case timeout, artifact writer, infra classification; 4 Tier-1 cases (boundary, condition, defaults, algorithm) on 2 repos | `--validate` 4/4; live run 4/4 fixed one-shot, 0 tampering, 0 false successes, 0 rollback violations, median 45.5s/fix |
| **B2 — full suite** ✅ DONE 2026-12-02 | 8 new Tier-1 cases (12 total, 3 repos) + 8 Tier-2 golden-PR replays (4 upstream repos); automated generators/importers (`harness/make_tier1_cases.py`, `harness/tier2_import.py`); per-case test scoping (files or node IDs) | `--validate` **20/20**; no live benchmark run yet (that is B3) |
| **B3 — headline run** ✅ DONE 2026-12-10 | pinned Hydrogen, 3 attempts, Tier 1 then Tier 2; Tier-2 reproduction-test scoping (`ACUTE_TEST_SELECTION`) | Tier 1: **12/12 fixed, pass@1 100%, median 49.9s, 15 calls, 0 violations**. Tier 2: **7/8 fixed (87.5%), pass@1 75.0%, retry recovery 100% (`008`), median 48.7s, 11 calls, 0 violations** (`007` `apply-rejected`) |
| **B4 — chain run** | preflight chain models; free-tier chain on Tier 1; optional 10-case repeat at another thinking level | chain row reported separately; retired models removed |

### 9.1 B2 case roster

Tier 1: 3 vendored repos (`calc.py`, `textutils.py`, `inventory.py`), 2 bugs per category
(algorithm, boundary, condition, state, defaults, errors).

| Tier-2 case | Upstream | PR | Category | Oracle scope |
|---|---|---|---|---|
| `tier2_001_all_unique_falsey_key` | more-itertools | #1311 | state | `tests/test_more.py` |
| `tier2_002_constrained_batches_limit` | more-itertools | #1270 | errors | `tests/test_more.py` |
| `tier2_003_chunked_negative_size` | more-itertools | #1223 | errors | `tests/test_more.py` |
| `tier2_004_indexedset_multi_update` | boltons | #474 | algorithm | `tests/test_setutils.py` |
| `tier2_005_splitlines_unicode` | boltons | #475 | boundary | `tests/test_strutils.py` |
| `tier2_006_bits_negative_index` | boltons | #450 | boundary | `tests/test_mathutils.py` |
| `tier2_007_quoted_escape_translation` | pyparsing | #696 | algorithm | one node ID |
| `tier2_008_asciidoc_alignment` | tabulate | #386 | algorithm | `test/test_output.py` |

## 10. Locked decisions

1. Suite: **12 Tier-1 + 8 Tier-2 = 20 cases**.
2. Attempts per case: **3** (matches `--attempts` default; 5 only if B4 leaves quota).
3. Headline: **pinned `gemini-4-hydrogen` primary; failover chain secondary; never mixed.**
4. Artifacts: **raw per-case JSON committed** under `benchmark/results/`.
5. Safety: test-restore before oracle + tampering flag; per-case hard timeout; model
   preflight before B4.
6. Tier-2 provenance: `origin.json` SHAs + patches committed while `benchmark/cases/tier2_*/repo/`
   is gitignored and auto-hydrated on demand via `harness/tier2_import.py`; oracle scoped to the
   PR's test files, or to named node IDs when the file is platform-fragile or slow.

## 11. What SWE-bench is — and what this is not

**SWE-bench** is a public dataset+harness from Princeton: real GitHub issues paired with the
merged PRs that fixed them, across 12 large Python repos. For each task the agent gets the
repo at the parent commit plus the issue text, and must emit a patch; grading applies the
PR's hidden tests **inside Docker** (legacy Python versions, heavy deps). Full set ≈ 2,294
tasks; Verified = 500; Lite = 300. There is no free hosted "submit your agent" service:
inference is yours (API quota), grading is local Docker (~120 GB cache for the full set;
slices need much less) or cloud via Modal / the SWE-bench team's `sb-cli`.

**Phase B is not SWE-bench.** It is a custom 20-case scoreboard with a local pytest
oracle. No Docker, no external leaderboard, no official score.

**Phase D bridge (later, not promised):** Acute edits files in place, so an adapter can
`git diff` the workspace after each run to produce SWE-bench `predictions.jsonl`.
Evaluation of a 15–25-task Lite/Verified slice would go through `--modal true` (or
`sb-cli`) for grading at near-zero local compute. The real blocker is Gemini free-tier
quota for generating patches (15–25 tasks ≈ several days), not Docker. If this lands, the
README may state "15–25 task SWE-bench Lite slice, custom agent patch generation, official
harness grading" — with the slice size and date, never as a full-benchmark score.

## 12. Non-goals

- Full SWE-bench (300–500 tasks): quota + Docker cost unrelated to what Phase B proves.
- Multi-language cases: patcher is Python-only until the `.ts` decision.
- Comparing against other agents/frameworks: not needed to prove this system works.
- Dollar cost: free tier is $0; calls and fresh-quota-days are the honest units.
