# Acute

Autonomous codebase patching agent — index your repo, describe a bug in plain English, get a byte-exact AST-guided patch.

New here (or returning after a while)? Read [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) — the full 30-minute codebase walkthrough.

---

## Phase B3 Scoreboard (Pinned `gemini-4-hydrogen`, max 3 attempts)

| Benchmark | Cases | Fix rate | pass@1 | Retry recovery | False succ. | Tampering | Rollback viol. | Median/fix | Calls/case (total) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Tier 1 synthetic (`b3_tier1`) | 12 | **100.0%** (12/12) | **100.0%** (12/12) | n/a | 0 | 0 | 0 | 49.9s | 1.25 (15) |
| Tier 2 golden-PR replay (`b3_tier2`, scoped) | 8 | **87.5%** (7/8) | **75.0%** (6/8) | **100.0%** (1/1) | 0 | 0 | 0 | 48.7s | 1.38 (11) |

- **Tier 1 ([`benchmark/results/b3_tier1/`](benchmark/results/b3_tier1/summary.json)):** 12 synthetic cases across 3 mini-repos (6 bug categories × 2); all 12 exited `tests-passed` on attempt 1 (3 cases needed 2 API calls after transient infra errors). Ran at commit `3056c3c` (before the `tree-sitter<0.26` pin and `ACUTE_EMBED_BATCH_SIZE` cap).
- **Tier 2 ([`benchmark/results/b3_tier2/`](benchmark/results/b3_tier2/summary.json)):** 8 golden-PR replays across 4 upstream repos (`more-itertools`, `boltons`, `pyparsing`, `tabulate`), with both Acute's internal [`TestRunner`](agent/tools/executor.py) and the oracle scoped to each PR's regression tests (`ACUTE_TEST_SELECTION` — claiming "passes the PR's regression tests", not the entire upstream suite). Outcomes: `7` `tests-passed` (`008` recovered on attempt 2 via live test-failure feedback), `1` `apply-rejected` (`tier2_007_quoted_escape_translation`).
- **Tier-2 commit provenance:** Cases `001`–`004` ran on `3056c3c` (with Tier-2 test scoping active), and cases `005`–`008` ran on `bb7f6e2` (`tier2_007` was re-run with the `.bak` rollback-cleanup fix in [`patcher.py`](agent/tools/patcher.py) / [`state.py`](agent/core/state.py) so `rollback_verified=True` and `rollback_violations=0`).

---

## Quick Start

```powershell
uv sync                                     # install dependencies
acute index                                 # build .agent_db from git-tracked .py/.js/.ts files
acute fix "your bug description"            # retrieve -> assemble XML -> patch + test repair loop
acute fix "..." --dry-run                   # preview unified diff without touching disk
uv run python verify_phase1.py              # 7/7 patcher & rollback guarantee suite (no LLM)
uv run python verify_fallback.py            # 10/10 model-failover suite (stubbed client)
uv run python -m harness.runner --validate  # validate all 20 benchmark cases (no LLM)
```
