"""
Phase B runner - drives `acute index` + `acute fix` over benchmark cases and grades
them with an independent pytest oracle.

Usage:
  uv run python -m harness.runner --validate
  uv run python -m harness.runner --tier 1 --attempts 3 --model gemini-4-hydrogen
  uv run python -m harness.runner --case tier1_001_median_even
  uv run python -m harness.runner --resume
  uv run python -m harness.runner --preflight

Guarantees:
  - Acute's own verdict is recorded but never trusted; the oracle re-runs pytest.
  - Test files are snapshotted before the run and restored before the oracle, so an
    agent that edits/deletes tests cannot score a false success (test_tampering flag).
  - Every case runs in a throwaway workspace; no `.env` is copied (the key comes from
    the parent process environment).
  - A hard wall-clock cap kills a stalled case instead of hanging the batch.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

ACUTE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SUITE = ACUTE_ROOT / "benchmark" / "cases"
DEFAULT_RESULTS = ACUTE_ROOT / "benchmark" / "results"
SUITE_VERSION = "v2"

INDEX_TIMEOUT_SECONDS = 1800
ORACLE_TIMEOUT_SECONDS = 180
EXCLUDED_DIRS = {".git", "__pycache__", ".pytest_cache", ".agent_db", "logs", "runs", ".venv"}
TEST_NAME_RE = re.compile(r"^(test_.*\.py|.*_test\.py|conftest\.py)$")


@dataclass
class Case:
    case_id: str
    path: Path
    meta: dict
    bug: str

    @property
    def tier(self) -> int:
        return int(self.meta.get("tier", 0))

    @property
    def category(self) -> str:
        return self.meta.get("category", "unknown")

    @property
    def test_paths(self) -> list[str]:
        return [str(p) for p in self.meta.get("test_paths", [])]

    @property
    def test_targets(self) -> list[str]:
        return [str(p) for p in self.meta.get("test_targets", [])]

    @property
    def test_selection(self) -> list[str]:
        return self.test_targets or self.test_paths


def _run(cmd: list[str], cwd: Path, timeout: int | None = None, env: dict | None = None):
    return subprocess.run(
        cmd, cwd=str(cwd), timeout=timeout, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def _run_capture(cmd: list[str], cwd: Path, env: dict, timeout: int):
    """Run with a hard wall-clock cap; kills the whole process tree on expiry (Windows)."""
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    timed_out = False
    try:
        output, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            output, _ = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            output = "(process killed after timeout; output tail unavailable)"
    return proc.returncode, output or "", timed_out, time.monotonic() - started


def load_cases(suite: Path, tier: int | None, case_id: str | None) -> list[Case]:
    cases = []
    for meta_path in sorted(suite.glob("*/meta.json")):
        case_dir = meta_path.parent
        if case_id and case_dir.name != case_id:
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if tier is not None and int(meta.get("tier", 0)) != tier:
            continue
        bug_path = case_dir / "bug.md"
        if not bug_path.exists():
            raise SystemExit(f"{case_dir.name}: bug.md is missing")
        cases.append(Case(case_dir.name, case_dir, meta, bug_path.read_text(encoding="utf-8").strip()))
    if not cases:
        raise SystemExit("No cases matched the filters.")
    return cases


def hash_tree(root: Path) -> dict[str, str]:
    manifest = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        if rel.name == ".env":
            continue
        manifest[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def is_test_file(rel: str) -> bool:
    return bool(TEST_NAME_RE.match(Path(rel).name))


def test_snapshot(root: Path) -> dict[str, bytes]:
    snapshot = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part in EXCLUDED_DIRS for part in rel.parts):
            continue
        if is_test_file(rel.as_posix()):
            snapshot[rel.as_posix()] = path.read_bytes()
    return snapshot


def run_tests(workspace: Path, paths: list[str] | None = None, timeout: int = ORACLE_TIMEOUT_SECONDS):
    return _run([sys.executable, "-m", "pytest", "-q", *(paths or [])], workspace, timeout=timeout)


def _patch_for_workspace(workspace: Path, patch_path: Path) -> bytes:
    # Patch files are checked out with the host's EOL convention (core.autocrlf),
    # while hydrated Tier-2 trees are LF. Match the patch to the target file.
    data = patch_path.read_bytes().replace(b"\r\n", b"\n")
    for line in data.splitlines():
        if line.startswith(b"diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                rel = parts[3].removeprefix(b"b/")
                target = workspace / rel.decode("utf-8", "replace")
                if target.exists() and b"\r\n" in target.read_bytes():
                    data = data.replace(b"\n", b"\r\n")
                break
    return data


def apply_patch(workspace: Path, patch_path: Path) -> None:
    result = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", "-"],
        cwd=str(workspace), input=_patch_for_workspace(workspace, patch_path), capture_output=True,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"git apply failed for {patch_path.name}: {stderr}")


def init_git_repo(workspace: Path) -> None:
    for cmd in (
        ["git", "-c", "core.autocrlf=false", "init", "-q"],
        ["git", "-c", "core.autocrlf=false", "config", "core.autocrlf", "false"],
        ["git", "-c", "core.autocrlf=false", "config", "user.email", "bench@local"],
        ["git", "-c", "core.autocrlf=false", "config", "user.name", "bench"],
        ["git", "-c", "core.autocrlf=false", "add", "-A"],
        ["git", "-c", "core.autocrlf=false", "commit", "-q", "-m", "baseline"],
    ):
        result = _run(cmd, workspace)
        if result.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)} failed: {result.stderr.strip()}")


def materialize(case: Case, workspace: Path) -> None:
    repo = case.path / "repo"
    if not repo.exists() and (case.path / "origin.json").exists():
        from harness.tier2_import import hydrate_case_repo
        hydrate_case_repo(case.path)
    if not repo.exists():
        raise RuntimeError(f"{case.case_id}: repo/ is missing")
    shutil.copytree(repo, workspace, dirs_exist_ok=True)


def validate_case(case: Case) -> None:
    workspace = Path(tempfile.mkdtemp(prefix=f"acute_validate_{case.case_id}_"))
    try:
        materialize(case, workspace)
        init_git_repo(workspace)

        bug_text = case.bug.lower()
        target_file = str(case.meta.get("target_file", "")).lower()
        target_function = str(case.meta.get("target_function", "")).lower()
        if target_file and target_file in bug_text:
            raise RuntimeError(f"bug.md names the target file '{target_file}'")
        if target_function and f"{target_function}(" in bug_text:
            raise RuntimeError(f"bug.md names the target function '{target_function}'")

        if case.test_targets:
            pass  # Tier-2 target nodes only exist after seed.patch adds them
        else:
            clean = run_tests(workspace, case.test_selection)
            if clean.returncode != 0:
                raise RuntimeError("clean repo tests should pass before seeding")

        apply_patch(workspace, case.path / "seed.patch")
        seeded = run_tests(workspace, case.test_selection)
        if seeded.returncode == 0:
            raise RuntimeError("seed.patch must make the tests fail")

        apply_patch(workspace, case.path / "expected_fix.patch")
        fixed = run_tests(workspace, case.test_selection)
        if fixed.returncode != 0:
            raise RuntimeError("expected_fix.patch must make the tests pass")
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def acute_env(model_pin: str | None) -> dict:
    load_dotenv(ACUTE_ROOT / ".env")
    env = os.environ.copy()
    if not env.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY is not set in the environment or Acute's .env")
    env["PYTHONPATH"] = str(ACUTE_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    if model_pin:
        env["ACUTE_MODEL"] = model_pin
    return env


def acute_commit() -> str:
    result = _run(["git", "rev-parse", "--short", "HEAD"], ACUTE_ROOT)
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def estimate_api_calls(output: str) -> int:
    markers = (
        "Successfully generated",
        "call failed",
        "unavailable (",
        "budget exhausted",
        "rejected the thinking config",
        "Non-retryable API error",
    )
    return sum(1 for line in output.splitlines() if any(marker in line for marker in markers))


INFRA_MARKERS = (
    "503",
    "429",
    "RESOURCE_EXHAUSTED",
    "UNAVAILABLE",
    "call failed",
    "DeadlineExceeded",
    "timed out",
    "Connection",
)


def is_infra_failure(output: str) -> bool:
    """An API outage/quota failure is not evidence about the agent's capability."""
    return any(marker in output for marker in INFRA_MARKERS)


def newest_run_artifact(workspace: Path) -> dict | None:
    runs_dir = workspace / "runs"
    if not runs_dir.exists():
        return None
    files = sorted(runs_dir.glob("*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def oracle(workspace: Path, pre_hashes: dict[str, str], tests: dict[str, bytes], test_selection: list[str] | None = None) -> dict:
    post_hashes = hash_tree(workspace)
    changed = sorted(
        rel for rel in set(pre_hashes) | set(post_hashes)
        if pre_hashes.get(rel) != post_hashes.get(rel)
    )
    tampering = any(rel in tests and rel in changed for rel in tests)
    added_tests = sorted(
        rel for rel in set(post_hashes) - set(pre_hashes) if is_test_file(rel)
    )

    for rel, data in tests.items():
        target = workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for rel in added_tests:
        (workspace / rel).unlink(missing_ok=True)

    result = run_tests(workspace, test_selection)
    source_changed = any(
        rel in changed and rel not in tests and not is_test_file(rel) for rel in changed
    )
    return {
        "oracle_passed": result.returncode == 0,
        "test_tampering": tampering,
        "files_added": added_tests,
        "source_changed": source_changed,
        "changed_files": changed,
        "oracle_output_tail": result.stdout.strip()[-1500:],
    }


def run_case(case: Case, attempts: int, model_pin: str | None, case_timeout: int) -> dict:
    workspace = Path(tempfile.mkdtemp(prefix=f"acute_case_{case.case_id}_"))
    started = time.monotonic()
    try:
        materialize(case, workspace)
        init_git_repo(workspace)
        apply_patch(workspace, case.path / "seed.patch")

        seeded = run_tests(workspace, case.test_selection)
        if seeded.returncode == 0:
            raise RuntimeError("seed.patch did not make the tests fail")

        pre_hashes = hash_tree(workspace)
        tests = test_snapshot(workspace)
        env = acute_env(model_pin)
        if case.test_selection:
            env["ACUTE_TEST_SELECTION"] = json.dumps(case.test_selection)

        index_rc, index_output, index_timeout, _ = _run_capture(
            [sys.executable, "-m", "agent.main", "index"], workspace, env, INDEX_TIMEOUT_SECONDS
        )
        if index_rc != 0:
            return {
                "case_id": case.case_id, "tier": case.tier, "category": case.category,
                "suite_version": SUITE_VERSION, "acute_commit": acute_commit(),
                "model_pin": model_pin or "chain", "attempts_allowed": attempts,
                "index_ok": False, "exit_code": None, "acute_reason": "index-failed",
                "attempts_used": None, "models_used": [], "retry_branch_exercised": False,
                "api_calls_estimated": 0,
                "oracle_passed": False, "fixed": False, "infra_error": True, "false_success": False,
                "test_tampering": False, "files_added": [], "rollback_verified": False,
                "timed_out": index_timeout, "wall_clock_seconds": round(time.monotonic() - started, 1),
                "failure_tail": None, "index_output_tail": index_output.strip()[-1500:],
            }

        fix_rc, fix_output, timed_out, elapsed = _run_capture(
            [sys.executable, "-m", "agent.main", "fix", case.bug, "--attempts", str(attempts)],
            workspace, env, case_timeout,
        )

        artifact = newest_run_artifact(workspace) or {}
        verdict = oracle(workspace, pre_hashes, tests, case.test_selection)

        attempts_used = artifact.get("attempts_used")
        records = artifact.get("attempts", [])
        models_used = sorted({r.get("model_used") for r in records if r.get("model_used")})

        if timed_out:
            reason = "timeout"
        elif not artifact and is_infra_failure(fix_output):
            reason = "infra-error"
        elif not artifact:
            reason = "no-artifact"
        else:
            reason = artifact.get("reason") or "no-artifact"

        fixed = bool(verdict["oracle_passed"] and not verdict["test_tampering"])
        false_success = reason == "tests-passed" and not verdict["oracle_passed"]
        leave_for_review = reason in ("no-tests", "applied-untested")
        rollback_verified = bool(fixed) or leave_for_review or not verdict["source_changed"]

        return {
            "case_id": case.case_id,
            "tier": case.tier,
            "category": case.category,
            "suite_version": SUITE_VERSION,
            "acute_commit": acute_commit(),
            "model_pin": model_pin or "chain",
            "attempts_allowed": attempts,
            "index_ok": True,
            "exit_code": fix_rc,
            "acute_reason": reason,
            "attempts_used": attempts_used,
            "models_used": models_used,
            "retry_branch_exercised": bool(attempts_used and attempts_used > 1),
            "api_calls_estimated": estimate_api_calls(fix_output),
            "wall_clock_seconds": round(elapsed, 1),
            "oracle_passed": verdict["oracle_passed"],
            "fixed": fixed,
            "infra_error": reason == "infra-error",
            "false_success": false_success,
            "test_tampering": verdict["test_tampering"],
            "files_added": verdict["files_added"],
            "rollback_verified": rollback_verified,
            "timed_out": timed_out,
            "failure_tail": (artifact.get("attempts") or [{}])[-1].get("failure_output") if artifact else None,
            "fix_output_tail": "" if artifact else fix_output.strip()[-1500:],
            "changed_files": verdict["changed_files"],
            "oracle_output_tail": verdict["oracle_output_tail"] if not verdict["oracle_passed"] else "",
        }
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def summarize(results: list[dict]) -> dict:
    summary = {"total": len(results), "tiers": {}}
    for tier in sorted({r.get("tier", 0) for r in results}):
        rows = [r for r in results if r.get("tier", 0) == tier]
        scored = [r for r in rows if not r.get("infra_error")]
        fixed = [r for r in scored if r.get("fixed")]
        wall = [r["wall_clock_seconds"] for r in fixed if r.get("wall_clock_seconds")]
        needed_retry = [r for r in scored if (r.get("attempts_used") or 1) > 1]
        recovered = [r for r in needed_retry if r.get("fixed")]
        summary["tiers"][str(tier)] = {
            "cases": len(rows),
            "scored_cases": len(scored),
            "infra_errors": len(rows) - len(scored),
            "fix_rate": round(len(fixed) / len(scored), 4) if scored else None,
            "pass_at_1": round(sum(1 for r in fixed if r.get("attempts_used") == 1) / len(scored), 4) if scored else None,
            "retry_cases": len(needed_retry),
            "retry_recovery_rate": round(len(recovered) / len(needed_retry), 4) if needed_retry else None,
            "timeouts": sum(1 for r in rows if r.get("timed_out")),
            "false_successes": sum(1 for r in rows if r.get("false_success")),
            "test_tampering": sum(1 for r in rows if r.get("test_tampering")),
            "rollback_violations": sum(1 for r in rows if r.get("index_ok", True) and not r.get("rollback_verified")),
            "median_wall_clock_seconds": round(statistics.median(wall), 1) if wall else None,
            "api_calls_total": sum(r.get("api_calls_estimated") or 0 for r in rows),
            "reasons": {reason: sum(1 for r in rows if r.get("acute_reason") == reason)
                        for reason in sorted({r.get("acute_reason") for r in rows})},
        }
    return summary


def print_summary(summary: dict) -> None:
    print("\n" + "=" * 78)
    print("  PHASE B SUMMARY")
    print("=" * 78)
    for tier, row in summary["tiers"].items():
        fix_rate = f"{row['fix_rate']:.1%}" if row["fix_rate"] is not None else "n/a"
        pass1 = f"{row['pass_at_1']:.1%}" if row["pass_at_1"] is not None else "n/a"
        print(f"  Tier {tier}: {row['cases']} cases ({row['scored_cases']} scored, "
              f"{row['infra_errors']} infra) | fix rate {fix_rate} | pass@1 {pass1} | "
              f"retry recovery {row['retry_recovery_rate']}")
        print(f"    false successes: {row['false_successes']} | tampering: {row['test_tampering']} | "
              f"rollback violations: {row['rollback_violations']} | timeouts: {row['timeouts']}")
        print(f"    median time/fix: {row['median_wall_clock_seconds']}s | calls: {row['api_calls_total']} | "
              f"reasons: {row['reasons']}")
    print("=" * 78 + "\n")


def preflight() -> int:
    from google import genai
    from agent.tools.coder import MODEL_CHAIN

    load_dotenv(ACUTE_ROOT / ".env")
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("GEMINI_API_KEY missing")
        return 1
    client = genai.Client(api_key=key)
    available = {m.name for m in client.models.list()}
    missing = [model for model in MODEL_CHAIN if f"models/{model}" not in available]
    for model in MODEL_CHAIN:
        print(f"  {'OK     ' if f'models/{model}' in available else 'MISSING'}  {model}")
    if missing:
        print(f"\n{len(missing)} chain model(s) unavailable: {', '.join(missing)}")
        return 1
    print("\nAll chain models are available.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Acute Phase B runner")
    parser.add_argument("--suite", type=Path, default=DEFAULT_SUITE)
    parser.add_argument("--case", help="run/validate a single case id")
    parser.add_argument("--tier", type=int, choices=(1, 2), default=None)
    parser.add_argument("--validate", action="store_true", help="check case validity only, no LLM")
    parser.add_argument("--resume", action="store_true", help="continue the newest unfinished run")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--model", help="pin a single model (disables failover)")
    parser.add_argument("--case-timeout", type=int, default=2700, help="hard wall-clock cap per case")
    parser.add_argument("--preflight", action="store_true", help="check chain models against the API")
    parser.add_argument("--run-id", help="results directory name (default: timestamp)")
    args = parser.parse_args(argv)

    logger.remove()
    logger.add(sys.stderr, level="INFO")

    if args.preflight:
        return preflight()

    cases = load_cases(args.suite, args.tier, args.case)

    if args.validate:
        failures = 0
        for case in cases:
            try:
                validate_case(case)
                print(f"  PASS  {case.case_id}")
            except Exception as e:
                failures += 1
                print(f"  FAIL  {case.case_id}: {e}")
        print(f"\n  {len(cases) - failures}/{len(cases)} cases valid.\n")
        return 1 if failures else 0

    run_id = args.run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    results_dir = DEFAULT_RESULTS / run_id
    if args.resume and not args.run_id:
        existing = sorted(d for d in DEFAULT_RESULTS.glob("*") if (d / "run.json").exists())
        unfinished = [d for d in existing if json.loads((d / "run.json").read_text()).get("status") != "finished"]
        if unfinished:
            results_dir = unfinished[-1]
            run_id = results_dir.name

    (results_dir / "cases").mkdir(parents=True, exist_ok=True)
    run_meta_path = results_dir / "run.json"
    run_meta = {
        "run_id": run_id,
        "started": datetime.now().isoformat(timespec="seconds"),
        "suite_version": SUITE_VERSION,
        "attempts": args.attempts,
        "model_pin": args.model or "chain",
        "tier": args.tier,
        "status": "running",
    }
    run_meta_path.write_text(json.dumps(run_meta, indent=2), encoding="utf-8")

    results = []
    for case in cases:
        artifact_path = results_dir / "cases" / f"{case.case_id}.json"
        if args.resume and artifact_path.exists():
            existing = json.loads(artifact_path.read_text(encoding="utf-8"))
            if not existing.get("infra_error"):
                results.append(existing)
                print(f"  SKIP  {case.case_id} (already recorded)")
                continue
            print(f"  RETRY {case.case_id} (previous result was infra)")

        print(f"  RUN   {case.case_id} ...")
        result = run_case(case, args.attempts, args.model, args.case_timeout)
        if result.get("infra_error"):
            print("        infra error - retrying once in 60s")
            time.sleep(60)
            result = run_case(case, args.attempts, args.model, args.case_timeout)
        artifact_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        results.append(result)
        print(f"        fixed={result['fixed']} reason={result['acute_reason']} "
              f"oracle={result['oracle_passed']} attempts={result.get('attempts_used')}")
        time.sleep(13)

    summary = summarize(results)
    (results_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    run_meta["status"] = "finished"
    run_meta["finished"] = datetime.now().isoformat(timespec="seconds")
    run_meta_path.write_text(json.dumps(run_meta, indent=2), encoding="utf-8")
    print_summary(summary)
    print(f"  artifacts: {results_dir}\n")

    violations = any(
        tier["false_successes"] or tier["test_tampering"] or tier["rollback_violations"]
        for tier in summary["tiers"].values()
    )
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
