# ACUTE — LLM Handoff File

> **Purpose:** paste this file into a new LLM session and continue working with zero context loss.
> It records: project identity, user protocol, environment, architecture, verified state,
> roadmap position, deferred decisions, and repo state.
>
> **Last updated:** 2026-12-02 — Phase B **B2 complete** (UNCOMMITTED): **20/20 cases
> valid** (12 Tier-1 + 8 Tier-2 golden-PR replays); runner scopes Tier-2 oracles to the PR's
> test files or node IDs; generators in `harness/`. B1 committed + pushed (`9d06ba2`).
> Previous: model failover + B1 pilot (4/4 one-shot); `verify_fallback.py` 10/10. Phase 2
> complete on `phase1-safeguards`; PR #13 open. Update this file at every milestone.

---

## 1. What this project is

**Acute** — a CLI agent that fixes bugs autonomously. User runs `acute index` once (builds a
local vector index over a git-tracked codebase), then `acute fix "<bug description>"`
which retrieves the most relevant code chunks, sends them + the bug to Gemini 4 Hydrogen
(free-tier chain: Hydrogen → 3.8 Flash → 3.6 Flash → 3.5 Flash-Lite, auto-failover on
quota/outage), receives a strict-JSON `MultiFilePatch`, and applies edits by AST-guided
byte-splicing.
It is the user's resume project; depth of understanding is its core deliverable.

## 2. THE USER — protocol for working with them (read this first)

- The user built Acute with Gemini's help, forgets details after breaks, and **must
  genuinely understand every decision** — it's a resume project to be defended in interviews.
- **Explain before building.** For every phase: present the problem, concept, and options
  → user approves → then code. Use PLAIN language; the user has said clearly that jargon-heavy
  explanations fail ("you are really bad at explaining" after a jargon-dense decision sheet).
  Explain with concrete scenarios, pictures of file states, before/after examples.
- **Questions must be simple.** Multiple-choice decision questions confused the user once
  (all five answered "I don't understand"); re-explain decisions with real examples instead.
- The user prefers: decisions made together, planning done fast, code done fast.
  They said: "planning I can't spend so much time on anymore; still want to understand and
  make every major decision / understand the reason behind every decision."
- Small typo-level fixes: just do them without ceremony. Medium+ work: explain first.
- Keep the user's own understanding alive: after significant work, offer short teach-backs.
- Commits: small, genuine, to-the-point messages; PR-based workflow; they ask about
  branching — recommend branches, they agreed once ("new branch right?").
- Two living docs must be updated as the project progresses:
  `docs/HANDOFF.md` (this file) and `docs/PROJECT_SUMMARY.md` (user-facing narrative).

## 3. Environment

- Windows 11, PowerShell 5.1 (no `&&`; use `cmd1; if ($?) { cmd2 }`). Git repo at
  `C:\Users\aryan\Documents\Acute`, remote `github.com/aryyann011/Acute`.
- Python 3.12 + `uv` package manager (`.venv` in repo). Run things as `uv run python ...`
  or `uv run acute ...`.
- `.env` contains `GEMINI_API_KEY` (git-ignored). One key, all free-tier models; quotas are
  tracked per model by Google, not per key.
- Optional env: `ACUTE_MODEL` (pin one model, disables failover — use for benchmarks),
  `ACUTE_THINKING` (minimal|low|medium|high, default medium).
- Tools: typer CLI, loguru logging (stderr at INFO + `logs/agent_run.log` DEBUG),
  tree-sitter (+ python & javascript grammars), fastembed (BAAI/bge-small-en-v1.5, 384-dim,
  local), qdrant-client 1.19 (local disk mode in `.agent_db/`), google-genai 2.33,
  pydantic, python-dotenv.
- **qdrant-client caveat:** the old `client.search()` API is REMOVED in 1.19; use
  `client.query_points(collection_name=..., query=vector, limit=...)` and read
  `response.points[i].payload`.

## 4. Architecture map (who does what)

```
agent/main.py               Typer CLI. Commands: index (working), fix (--dry-run / --attempts
                            1-5 default 3 / --no-tests). Owns: embed → search → XML → first
                            Gemini call → dry-run branch; delegates real runs to state.run_fix_loop;
                            exit code 0 iff tests-passed / applied-untested / no-tests.
agent/rag/scanner.py        git ls-files -> filtered file list (.py/.js/.ts)
agent/rag/ingest.py         CodeChunker: tree-sitter AST -> one chunk per function/method/
                            arrow-fn + file-header imports; class context prepended
agent/rag/embedder.py       VectorEmbedder: chunk text -> 384-dim via FastEmbed BGE;
                            token sliding-window (max 500, overlap 100) for oversized fns;
                            embed_text() for bug reports at query time
agent/rag/vector_store.py   QdrantDB: local Qdrant in .agent_db/, collection "codebase",
                            Distance.COSINE; recreate_collection + upsert; search() via
                            query_points returning payloads
agent/core/memory.py        CodeChunk (pydantic) validation firewall; ContextManager
                            assembles XML <codebase_context> doc, drops malformed chunks
agent/core/prompts.py       SYSTEM_PROMPT + first_attempt_prompt + retry_prompt
                            (retry carries previous patch + verbatim failure tail +
                            "don't return an identical edit" instructions)
agent/core/state.py         run_fix_loop: per attempt stop-gates first (no-progress:
                            identical code tuples; stuck-echo: same first-error-line twice,
                            extracted with priority Error->FAILED->assert because pytest
                            prints the assert-source echo before the real exception),
                            lazy snapshots (patcher.snapshot_file), sequential
                            patch_file(create_backup=False), TestRunner verdict branching;
                            restores repo byte-identical on every negative outcome except
                            leave-for-review ones; RunOutcome{fixed, reason, attempts_used,
                            records[AttemptRecord]}; reason vocab: tests-passed | no-tests |
                            applied-untested | no-progress | stuck-on-same-error |
                            attempts-exhausted | apply-rejected | patch-generation-failed |
                            snapshot-failed
agent/tools/coder.py        CodePatch/MultiFilePatch schemas; Coder -> Gemini 4 Hydrogen with
                            free-tier failover chain (3.8-flash, 3.6-flash, 3.5-flash-lite),
                            prompts from core.prompts, thinking_config via ACUTE_THINKING
                            (default medium, dropped on rejection), error policy: 429/404/403
                            advance model, 5xx retry once (2s) then advance, other 4xx abort;
                            TOTAL_CALL_BUDGET=6, sticky cursor, self.model_used recorded;
                            returns parsed model or None
agent/tools/executor.py     TestRunner: detect_test_command (pytest signals: pytest.ini /
                            setup.cfg / conftest.py / [tool.pytest] / tests/test_*.py /
                            tests/*_test.py / root test_*.py / root *_test.py -> [sys.executable,
                            -m, pytest, -q]; package.json test script -> npm via shutil.which;
                            else None) + run(timeout=60): subprocess cwd=repo, captured output,
                            TimeoutExpired -> timed_out verdict; TestResult{ran, passed,
                            command, output(last ~200 lines), elapsed_seconds, timed_out}
agent/tools/patcher.py      CodePatcher: snapshot_file / patch_file / restore_file;
                            tree-sitter query finds target function node; FOUR GATES before
                            any write (Phase 1 D3): textwrap.dedent incoming code -> ast.parse
                            gate -> re-indent by file's own prefix (_line_prefix_at) -> ast.parse
                            the WHOLE spliced file in memory; dry_run branch prints difflib
                            unified diff instead of writing; VS Code diff view (skipped when
                            create_backup=False or dry_run)
harness/recorder.py         record_run: runs/<timestamp>.json per fix() run (git-ignored):
                            bug, flags, reason, attempts_used, per-attempt records with
                            model_used (which model actually served the patch) and truncated
                            failure tails; never raises
verify_phase1.py            6-case guarantee suite (no LLM; surgical patch, indent gate,
                            broken/garbage rejection, transaction rollback, dry-run no-write).
verify_fallback.py          10-case failover suite (stubbed client, no network): 429 advance,
                            503 retry/advance, 400 abort, thinking-drop, 6-call budget,
                            sticky cursor, model_used, ACUTE_MODEL pin, timeout-advance.
harness/runner.py           Phase B benchmark runner: case loading/validation, temp workspace +
                            git init, seed/expected-fix patches, independent pytest oracle on
                            RESTORED test files (tampering guard), Tier-2 oracle scoped to
                            test_paths/test_targets, infra-error vs capability classification,
                            per-case hard timeout with process-tree kill, results JSON + summary.
harness/make_tier1_cases.py Regenerates all 12 Tier-1 synthetic cases from in-file specs.
harness/tier2_import.py     Builds a Tier-2 case from a merged PR (gh API + git): parent tree
                            snapshot, test diff -> seed.patch, source diff -> expected_fix.patch,
                            origin.json with repo/PR/SHAs; --prune/--prune-images/--prune-globs
                            drop non-code assets. Requires gh auth + network.
benchmark/cases/            20 cases: 12 Tier-1 (3 mini-repos, 2 per category) + 8 Tier-2
                            golden-PR replays (more-itertools x3, boltons x3, pyparsing x1,
                            tabulate x1). Each: repo/, seed.patch, expected_fix.patch,
                            bug.md (symptom only), meta.json (Tier 2 also origin.json).
benchmark/results/          committed per-run artifacts: cases/<id>.json, summary.json, run.json.
agent/core/planner.py       EMPTY placeholder (Phase C agentic planner)
agent/rag/retriever.py      EMPTY placeholder (unused; decide fate in cleanup)
agent/core/coder.py         EMPTY duplicate of tools/coder.py (decide fate in cleanup)
test_patcher.py             scratch round-trip test for patcher (untracked)
dummy_target.py / .bak      scratch fixture (untracked)
```

## 5. Verified current state (as of last update)

ALL of these were actually executed and verified — not assumed:

- Every module compiles and imports cleanly (`py_compile` + imports).
- `acute index` works end-to-end (model loads, chunks embedded, Qdrant upserts OK).
- Retrieval works: real bug-like query returned relevant chunks from `.agent_db`.
- `ContextManager.assemble_xml_context` produced valid XML from live chunks.
- `test_patcher.py` round-trip: patch applied surgically, `do_not_touch_this` survived.
- **Phase 1 Decision 1+2 verified:** transaction simulation where edit 1 succeeds, edit 2
  fails (missing function) → BOTH files restored byte-identical to originals; file still compiles.
- **Phase 2 verified (all actually executed):**
  - Executor sandbox 4/4: passing suite; failing suite (tail contains the real error
    text); no-test-signal repo → ran=False honestly; 30s-hanging test killed at 2s
    (timed_out=True).
  - Repair-loop sandbox 5/5 (real patcher gates + real pytest): fail-then-fix (attempt 2
    informed by feedback, tests green, patch on disk); identical-patch → no-progress, repo
    untouched; 3 distinct failures → attempts-exhausted, repo byte-identical;
    `--no-tests` → applied-untested, patch left; test-less repo → no-tests, patch left.
  - One bug caught by the sandbox and fixed: first-error-line extraction used to grab
    pytest's assert-source echo before the exception, falsely triggering the stuck-gate;
    fixed with priority Error → FAILED → assert.
  - Regression: verify_phase1.py still 6/6 after all Phase 2 changes.
- **Live Gemini E2E ×2 (2026-11-08, temp git repo):** JWT two-dots bug (attempt 1,
  `tests-passed`) and median even-length bug (attempt 1, `tests-passed`); both runs
  recorded to runs/*.json with full attempt records. A third E2E attempt hit a real
  Gemini 503 ("high demand") → motivated the coder backoff fix now in place. The live
  *retry branch* remains stub-proven only (both live fixes were one-shot).
- **Model failover verified (2026-11-21, all executed):**
  - `verify_fallback.py` 10/10 with a stubbed client: 429 advances with zero sleep, 503
    retries once then succeeds, exhausted 503 retries advance, 400 aborts without hopping,
    thinking-config rejection retries without it, call budget caps at 6, sticky cursor
    skips the dead model, `model_used` names the real server, `ACUTE_MODEL` pins one model,
    a call timeout advances the chain instead of repeating the hang.
  - Live E2E in a fresh temp git repo: median even-length bug, `gemini-4-hydrogen`,
    `tests-passed` on attempt 1, artifact shows `"model_used": "gemini-4-hydrogen"`.
    The first call returned a real 503; the same-model retry recovered it ~3.5 min later.
- **Phase B2 suite verified (2026-12-02, all executed):** `--validate` **20/20**.
  Every Tier-1 case: clean green → seed red → reference fix green; no bug report names the
  target file/function. Every Tier-2 case: seed (PR test diff) red → reference (PR source
  diff) green, scoped to the PR's test file or node ID. Rejected: pyparsing PR #641 (its
  regression test passed at base on Python 3.12, so it was not a real FAIL_TO_PASS).
  Platform note: boltons' full suite has a Windows newline failure unrelated to the bug,
  hence per-PR test scoping.
  - Executor gap found by that E2E and fixed: root-level `test_*.py` files (no `tests/`
    dir, no pytest config) were not detected → reported `no-tests`. Detection now covers
    root `test_*.py` / `*_test.py`, `tests/*_test.py`, and `conftest.py`. Re-run confirmed
    `Running tests: ... -m pytest -q` → `tests-passed`.
  - Regression: verify_phase1.py still 6/6.

## 6. Key data shapes

- **Chunk dict (everywhere in the pipeline):**
  `{filepath: str(abs), name: str, type: str, start_line: int, end_line: int, content: str}`
  — plus `vector: list[float]` after `VectorEmbedder.process_chunks`.
- **Qdrant point:** `PointStruct(id=uuid4 str, vector=384 floats, payload=chunk dict)`.
  `search()` returns list of payloads (chunk dicts).
- **Coder output:** `MultiFilePatch{edits: [CodePatch{filepath, target_function,
  explanation, fixed_code}]}` — pydantic, from Gemini structured output.
- **Patcher API now:** `snapshot_file(file_path) -> Path|None`,
  `patch_file(file_path, target_function, new_code, create_backup=True, dry_run=False) -> bool`,
  `restore_file(file_path, backup_path) -> bool`.
- **Executor API:** `TestRunner(repo_path)`, `.detect_test_command() -> list[str]|None`,
  `.run(timeout_seconds=60) -> TestResult{ran, passed, command, output, elapsed_seconds, timed_out}`.
- **State API:** `run_fix_loop(first_patch, bug_report, xml_context, coder, patcher, tester,
  max_attempts=3, run_tests=True, test_timeout=60) -> RunOutcome`;
  `AttemptRecord{attempt, applied, test_ran, test_passed, test_timed_out, failure_output,
  first_error_line}`; `RunOutcome{fixed, reason, attempts_used, records}`.
- **Recorder API:** `record_run(outcome, bug_report, no_tests, runs_dir="runs") -> Path|None`.
- **Prompts API:** `SYSTEM_PROMPT`, `first_attempt_prompt(bug, xml) -> str`,
  `retry_prompt(bug, xml, previous_patch, failure_output) -> str`
  (previous_patch is duck-typed to avoid a core↔tools import cycle).

## 7. Roadmap position & next steps

- **Phase 0 (stabilize): DONE.** All one-line fixes landed in 4 commits on branch
  `phase0-fixes` (pushed; PR not yet opened/merged as of last update).
- **Phase 1 (close the loop): COMPLETE — all five decisions built and verified.**
  DONE: Decision 1 — apply-loop lives in `fix()` (CLI orchestrates); Decision 2 —
  all-or-nothing transaction (snapshot every target file once BEFORE any edit, abort +
  rollback all on any failure); Decision 3 — syntax gate + indentation normalization in
  the patcher (textwrap.dedent + ast.parse of incoming code, re-indent by the file's own
  prefix detected from bytes before start_byte, full-file parse gate BEFORE writing —
  invalid code physically cannot reach disk, gate returns False → transaction rolls back);
  Decision 4 — `--dry-run` flag on fix() (same code path + gates, prints difflib unified
  diff, writes nothing, snapshot phase skipped); Decision 5 — `verify_phase1.py` suite
  (6 assert-cases, all green) + **real Gemini end-to-end run** in a temp git repo
  (index -> fix -> patch applied: JWT two-dots check added, unrelated function untouched,
  .bak created).
  Known quirks to remember: `textwrap.dedent` removes uniform prefix only (worked for the
  real Gemini output); Typer makes `index(path: str = ".")` an OPTION, so `acute index .`
  errors — must run `acute index` (defaults to cwd); decorators above the target function
  live OUTSIDE the spliced byte range (preserved, but if Gemini echoes the decorator it
  would duplicate — not yet handled/design decision pending).
- **Phase 2 (agent loop): COMPLETE.** executor.py TestRunner (detection + subprocess +
  60s timer + honest 4-way verdict with output tail); state.py run_fix_loop (stop-gates:
  no-progress on identical code tuples, stuck-echo on repeated first-error-line; lazy
  run-level snapshots; rollback-to-byte-identical on every negative outcome except
  leave-for-review verdicts); prompts.py (first + informed retry templates); coder.py
  gained previous_patch/failure_output params; harness/recorder.py writes
  runs/<timestamp>.json (git-ignored); main.py slimmed: loop delegated, new flags
  --attempts (1–5, default 3) and --no-tests, exit 0 iff tests-passed/applied-untested/
  no-tests.
- **Model failover: DONE (uncommitted, 2026-11-21).** Free-tier quota discovery: the key
  serves Hydrogen/3.8/3.6 Flash at 20 RPD each, 3.5 Flash-Lite at 500 RPD; Pro/flagship
  models are paid-only on this tier. coder.py now runs a 4-model chain with a
  quota-aware error policy (429/404/403 advance, 5xx retry once then advance, other 4xx
  abort), thinking level via ACUTE_THINKING, sticky cursor, TOTAL_CALL_BUDGET=6, and
  model_used exported per call; AttemptRecord + recorder artifacts carry model_used so
  Phase B can attribute each fix to the model that served it. verify_fallback.py 10/10.
  Executor detection extended to root-level test files.
- **Phase B (scoreboard): B1 + B2 COMPLETE and pushed; B3 IN PROGRESS.** Design in
  `docs/PHASE_B_DESIGN.md`: 12 Tier-1 synthetic + 8 Tier-2 golden-PR replays, one runner,
  independent oracle, pinned Hydrogen headline vs chain secondary. B1 delivered the runner
  MVP (validation, test-restore oracle + tampering flag, infra vs capability, hard timeouts,
  artifacts) and a 4-case pilot: **4/4 fixed, all one-shot, 0 false successes, 0 tampering,
  0 rollback violations, median 45.5s/fix, 5 API calls.** Two pilot incidents fixed:
  (1) transient 503s in pinned mode produced no patch → now `infra-error`, retried once,
  excluded from the fix-rate denominator; (2) a stalled call blew a 2700s cap by ~35 min →
  process-tree kill hardened + `ACUTE_API_TIMEOUT_MS` (default 600000 ms) per call.
- **B2 delivered:** 12 Tier-1 cases (3 mini-repos, exactly 2 per category: algorithm,
  boundary, condition, state, defaults, errors) and 8 Tier-2 replays (more-itertools #1311/
  #1270/#1223, boltons #474/#475/#450, pyparsing #696, tabulate #386), built by
  `harness/make_tier1_cases.py` / `harness/tier2_import.py`. Runner adds per-case test
  scoping: `test_paths` (PR test file) or `test_targets` (pytest node IDs). `--validate`
  **20/20**. Rejected pyparsing #641 because its test did not fail at base on Python 3.12.
  Committed/pushed: `ea78cb0`, `0771212`, `9c7a77b`, `5bca955`. Tier-2 snapshots were pruned
  of docs images/generated HTML (17.92 MB → 7.39 MB); pruned paths recorded in
  `origin.json.pruned`.
- **B3 Tier 1 DONE** (`benchmark/results/b3_tier1/`, pushed in `3056c3c`): pinned
  `gemini-4-hydrogen`, 3 attempts, suite v2. **12/12 fixed, fix rate and pass@1 100%**,
  median 49.9s/fix, 15 API calls (10 cases one call; 008/011/012 two calls after transient
  infra), 0 false successes, 0 tampering, 0 rollback violations, 0 timeouts, all
  `tests-passed`. `retry_branch_exercised=false` (only infra retries).
- **B3 Tier 2 IN PROGRESS** (`benchmark/results/b3_tier2/`, uncommitted): the first run was
  invalid because the agent's internal TestRunner ran the whole upstream suite; boltons'
  Windows `test_reverse_iter_lines` noise caused false `stuck-on-same-error`. Fixed by
  exporting `ACUTE_TEST_SELECTION` (the PR's reproduction tests) for Tier 2. A second full run
  then fixed **001–004 one-shot (4/4 scored, 0 violations)**; **005–008 first hit Hydrogen
  503s, then the 20-RPD daily cap** (`429 RESOURCE_EXHAUSTED`, retry ~16h), and are recorded
  as `infra-error`. `--resume` now retries infra artifacts. Median 51.9s/fix on the scored
  cases; 12 calls.
- **Two dependency incidents:** (1) `tree-sitter 0.26.0` crashes with a native access
  violation (`0xC0000005`) chunking more-itertools `more.py` → pinned
  `tree-sitter>=0.25.2,<0.26`; Tier 1 ran before the pin (small repos, results unaffected).
  (2) FastEmbed's default batch 256 tried a ~3.1 GB ONNX buffer → added
  `ACUTE_EMBED_BATCH_SIZE` (8 in benchmark runs). Index cap 30 min; pyparsing builds 4,496
  chunks.
- **B3 next:** after the quota reset (~16h from the 429), `uv run python -m harness.runner
  --tier 2 --model gemini-4-hydrogen --attempts 3 --run-id b3_tier2 --resume` (skips 001–004,
  retries 005–008). Then commit the Tier-2 artifacts, publish the README rows, and run B4
  chain after `--preflight`. Practical constraint: strong-model capacity is ~60 calls/day
  across the three 20-RPD models; 20 cases × ≤3 attempts spans ~2-3 days. The Tier-1 run used
  15 calls. A resume attempt on 2026-12-07 confirmed the cap with the API's retry-after.
  Uncommitted at handoff: the tree-sitter pin (`pyproject.toml`/`uv.lock`), embedder batch
  cap, Tier-2 scoping in `agent/tools/executor.py` + `harness/runner.py`, resume-infra fix,
  and the `b3_tier2`/`b3_tier2_unscoped`/`b3_scoped_probe` result dirs. Hands-off fixtures
  `dummy_target.py`, `dummy_target.py.bak`, `test_patcher.py` are untracked.
- **Phase C (agentic tool loop): NOT STARTED.** Model-called tools: read_file, grep,
  apply_edit (gated), run_tests; bounded turns + context budgeting + cost caps; RAG
  demoted to starting map; the existing gates/rollback become tool-level wrappers.
  Model-swap question is now settled for the free tier: Hydrogen is the strongest model
  available on the key; Pro models are paid-only. Revisit only if billing is added.
- **Phase D (retrieval quality): NOT STARTED.** delta-sync (SHA-256 manifest, deterministic
  uuid5 IDs, delete-by-filepath, payload indexes), AST-boundary sub-chunking (replace token
  sliding-window), query_embed usage, filepath/lang filters, token-budgeted context
  (Gemini count_tokens, NOT tiktoken), dedup overlapping sub-chunks — driven by Phase C's
  failure patterns.
- **Phase 5 (production polish): NOT STARTED.** Dockerfile, FastAPI service, Qdrant server
  container, K8s (kind/k3s) deploy per user's interest in the "agents on K8s" angle, CI,
  README w/ metrics table, DECISIONS.md/ADRs.

## 8. Deferred decisions (with the working recommendation)

| # | Decision | Recommendation on the table | Status |
|---|---|---|---|
| 1 | Apply-loop location | main.py orchestrates (accepted) | DONE |
| 2 | Batch failure policy | all-or-nothing + rollback (accepted) | DONE |
| 3 | Indentation strategy | dedent + re-indent; reject wrong-relative | DONE (D3) |
| 4 | Dry-run view | difflib unified diff per edit | DONE (D4) |
| 5 | Phase 1 verification depth | unit asserts + one sandbox E2E call | DONE (D5) |
| 6 | .ts support | parsed with JS grammar today; either drop .ts or add tree-sitter-typescript | unpicked (must land before Phase C) |
| 7 | core/coder.py vs tools/coder.py, retriever.py vs vector_store.py | delete empty duplicates, keep one source of truth | unpicked |
| 8 | Untracked fixtures (test_patcher.py, dummy_target.py) | fold tests into real suite in Phase B | unpicked |
| 9 | Temp e2e sandbox repos (opencode temp dir) | contain copied `.env` — delete after each E2E | DONE (deleted 2026-11-21) |

## 9. Repo / git state

- Branch `phase1-safeguards` from synced main (e41e0b6, PRs #10/#11 already MERGED by user).
- Pushed to origin/phase1-safeguards: 31e7148 (gates), c217b01 (dry-run), 2a15893
  (verify suite), 071b367 (docs), 9895302 (executor), df8d520 (repair loop), 520adb1
  (recorder), b045721 (API backoff), 74bf155 + edce29c (model failover + docs), 6f1b70e +
  f4c3b1c + 9d06ba2 (B1 runner + pilot + docs), ea78cb0 + 0771212 + 9c7a77b + 5bca955 (B2
  suite + docs + snapshot pruning), 3056c3c (B3 Tier-1 artifacts). PR #13 open (user merges).
- UNCOMMITTED on top (2026-12-07): `tree-sitter` pin (`pyproject.toml`/`uv.lock`), embedder
  batch cap (`agent/rag/embedder.py`), Tier-2 reproduction-test scoping
  (`agent/tools/executor.py`, `harness/runner.py`), resume-retries-infra fix, index cap
  1800s, `changed_files`/`fix_output_tail` artifacts, doc updates, and result dirs
  `benchmark/results/b3_tier2/` (4 fixed, 4 infra), `b3_tier2_unscoped/` (invalidated run,
  kept as evidence), `b3_scoped_probe/` (004 apply-rejected probe). User has not asked for
  this commit yet.
- Untracked (intentional): `test_patcher.py`, `dummy_target.py`, `dummy_target.py.bak`.

## 10. Known pitfalls / gotchas

- **Relative paths:** `.agent_db` is relative to CWD — running from another directory
  misses the DB; scanner needs a git repo.
- **Windows line endings:** git prints CRLF/LF warnings on commit; harmless, expected.
- **Qdrant local `__del__` traceback** at interpreter shutdown after searches — harmless,
  portalocker unlock quirk in one-liner runs; not a pipeline failure.
- **Embedder loads models on first use per process** (~15–40s; HF cache in AppData temp).
  There's a benign symlink warning on Windows.
- **Low-RAM machines:** FastEmbed + OpenBLAS can fail with "Memory allocation still failed"
  when free RAM is tight (<1 GB). Workaround: set `OPENBLAS_NUM_THREADS=1`,
  `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1` before running. FastEmbed's default batch 256
  also OOMs at ~3.1 GB on large files: `ACUTE_EMBED_BATCH_SIZE=8` in benchmark runs.
  Not a code bug.
- **tree-sitter pin:** 0.26.0 has a native access violation (`0xC0000005`) on some large
  modules (`more.py`); use `>=0.25.2,<0.26`. Tier-1 B3 artifacts predate the pin.
- **Hydrogen latency:** with thinking level medium, a patch call took 3.5–5 min on the
  free tier; plan timeouts/time budgets around it (a 3-attempt run can take 15 min). One
  call stalled >60 min during the B1 pilot: `ACUTE_API_TIMEOUT_MS` (default 600000 ms) now
  bounds each call, and the runner has a hard per-case cap with process-tree kill.
- **Benchmark scoring rule:** API outages are not capability failures. `no-artifact` runs
  with 429/5xx markers are marked `infra-error`, retried once, and excluded from the fix
  rate denominator. Never let a quota problem flatter or slander the agent.
- **Free-tier data use:** inputs may be used by Google to improve products — fine for this
  project, but don't point the agent at private code without that in mind.
- **Coder import cost:** google-genai client init requires GEMINI_API_KEY; missing key
  logs an error but the client is still constructed (degraded — fails at call time).
- **CodeChunker instance state:** `self.chunks` never cleared; constructing twice in one
  process would duplicate (CLI usage is fine).
- Loguru: never call `logger.info()` with no message.

## 11. How to continue (recommended openings, in order)

1. Commit + push the uncommitted B3 harness fixes (tree-sitter pin, embed batch cap, Tier-2
   scoping, resume-retries-infra, index cap) and doc updates on `phase1-safeguards` (user must
   say go), update PR #13.
2. After the Hydrogen quota resets (~16h from the 429), resume Tier 2: `--tier 2 --model
   gemini-4-hydrogen --attempts 3 --run-id b3_tier2 --resume` runs 005–008 only. Then commit
   the final artifacts and publish the README table. Then B4 chain run after `--preflight`.
   Keep the user protocol in §2 strictly (explain before edits, wait for go,
   no paragraph-bombing).
3. Update §5/§6/§7/§9 of this file at every milestone; keep PROJECT_SUMMARY.md alongside.
