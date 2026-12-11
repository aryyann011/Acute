"""Build a Tier-2 golden-PR replay case from a merged GitHub pull request.

Requires the GitHub CLI (`gh`) to be authenticated and network access.

The case pins the commit the PR was merged onto and splits the merged diff:
  - test-file changes  -> seed.patch        (the regression test)
  - source-file changes -> expected_fix.patch (the reference fix)
The parent tree becomes repo/. meta.json records test_paths so the oracle runs
exactly the PR's regression tests (SWE-bench FAIL_TO_PASS semantics); origin.json
records the PR and both commit SHAs for provenance.

Usage:
  uv run python -m harness.tier2_import --repo OWNER/NAME --pr 123 \
      --case tier2_009_short_name --bug "symptom only, no file/function names"
  uv run python -m harness.tier2_import --hydrate
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmark" / "cases"
WORK = Path(tempfile.gettempdir()) / "acute_tier2"
REPOS = WORK / "repos"

IGNORE = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".tox", "*.pyc")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".webp"}


def gh_json(*args):
    out = subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip())
    return json.loads(out.stdout)


def git(args, cwd):
    out = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def is_test_path(path):
    parts = path.split("/")
    name = parts[-1]
    return (
        name == "conftest.py"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or "tests" in parts[:-1]
        or "test" in parts[:-1]
    )


def _cached_repo_dir(slug: str) -> Path:
    owner, name = slug.split("/")
    repo_dir = REPOS / f"{owner}__{name}"
    if not repo_dir.exists():
        REPOS.mkdir(parents=True, exist_ok=True)
        print(f"cloning {slug} ...")
        subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout", f"https://github.com/{slug}.git", str(repo_dir)],
            check=True,
        )
    return repo_dir


def ensure_repo(slug, merge_sha):
    repo_dir = _cached_repo_dir(slug)
    print(f"fetching {merge_sha[:10]} ...")
    git(["fetch", "--depth=2", "origin", merge_sha], repo_dir)
    parent = git(["rev-parse", "FETCH_HEAD^"], repo_dir).strip()
    git(["checkout", "-f", "-q", parent], repo_dir)
    return repo_dir, parent


def ensure_parent_commit(slug: str, parent_sha: str) -> Path:
    repo_dir = _cached_repo_dir(slug)
    has_commit = subprocess.run(
        ["git", "cat-file", "-e", f"{parent_sha}^{{commit}}"],
        cwd=str(repo_dir),
        capture_output=True,
    ).returncode == 0
    if not has_commit:
        print(f"fetching {slug}@{parent_sha[:10]} ...")
        git(["fetch", "--depth=1", "origin", parent_sha], repo_dir)
    git(["checkout", "-f", "-q", parent_sha], repo_dir)
    return repo_dir


def _prune_entry(case_repo: Path, rel: str, missing_ok: bool = False) -> None:
    target = case_repo / rel
    try:
        target.resolve().relative_to(case_repo.resolve())
    except ValueError:
        raise SystemExit(f"refusing to prune outside the snapshot: {rel}")
    if target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        target.unlink()
    elif not missing_ok:
        raise SystemExit(f"prune target not found: {rel}")


def hydrate_case_repo(case_dir: Path, force: bool = False) -> Path:
    """Hydrate benchmark/cases/<case>/repo/ from origin.json if missing locally."""
    case_repo = case_dir / "repo"
    if case_repo.exists() and not force:
        return case_repo
    origin_path = case_dir / "origin.json"
    if not origin_path.exists():
        raise RuntimeError(f"{case_dir.name}: repo/ and origin.json are both missing")
    origin = json.loads(origin_path.read_text(encoding="utf-8"))
    repo_dir = ensure_parent_commit(origin["repo"], origin["parent_commit"])

    staging = case_dir / ".repo.hydrating"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        shutil.copytree(repo_dir, staging, ignore=IGNORE, symlinks=False)
        for rel in origin.get("pruned", []):
            _prune_entry(staging, rel, missing_ok=True)
        if case_repo.exists():
            shutil.rmtree(case_repo)
        staging.rename(case_repo)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return case_repo


def hydrate_all(case_id: str | None = None, force: bool = False) -> list[Path]:
    """Hydrate missing Tier-2 case repo/ directories from their committed origin.json."""
    hydrated = []
    for origin_path in sorted(CASES.glob("tier2_*/origin.json")):
        case_dir = origin_path.parent
        if case_id and case_dir.name != case_id:
            continue
        had_repo = (case_dir / "repo").exists()
        repo = hydrate_case_repo(case_dir, force=force)
        if not had_repo or force:
            print(f"hydrated {case_dir.name}/repo")
        hydrated.append(repo)
    return hydrated


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hydrate", action="store_true", help="hydrate missing Tier-2 repo/ trees from origin.json")
    ap.add_argument("--force", action="store_true", help="re-hydrate even if repo/ already exists")
    ap.add_argument("--repo")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--case")
    ap.add_argument("--bug")
    ap.add_argument("--category", default="golden-pr")
    ap.add_argument("--difficulty", default="medium")
    ap.add_argument("--notes", default="")
    ap.add_argument("--targets", nargs="*", default=[], help="pytest node ids; defaults to the changed test files")
    ap.add_argument("--prune", nargs="*", default=[], help="repo-relative paths to drop from the snapshot")
    ap.add_argument("--prune-images", action="store_true", help="drop documentation images from the snapshot")
    ap.add_argument("--prune-globs", nargs="*", default=[], help="repo-relative glob patterns to drop from the snapshot")
    args = ap.parse_args()

    if args.hydrate:
        hydrate_all(args.case, force=args.force)
        return
    if not (args.repo and args.pr and args.case and args.bug):
        ap.error("--repo, --pr, --case, and --bug are required unless --hydrate is set")

    pr = gh_json(f"repos/{args.repo}/pulls/{args.pr}")
    merge = pr["merge_commit_sha"]
    if not merge:
        raise SystemExit("PR has no merge commit")
    repo_dir, parent = ensure_repo(args.repo, merge)

    changed = [line.split("\t") for line in git(["diff", "--name-status", parent, merge], repo_dir).splitlines() if line.strip()]
    test_files = [p for status, p in changed if status != "D" and is_test_path(p)]
    source_files = [p for status, p in changed if status != "D" and not is_test_path(p) and p.endswith(".py")]
    if not test_files:
        raise SystemExit(f"no test files changed: {changed}")
    if not source_files:
        raise SystemExit(f"no source .py files changed: {changed}")

    case_dir = CASES / args.case
    if case_dir.exists():
        shutil.rmtree(case_dir)
    shutil.copytree(repo_dir, case_dir / "repo", ignore=IGNORE, symlinks=False)

    case_repo = case_dir / "repo"
    pruned = []
    for rel in args.prune:
        _prune_entry(case_repo, rel, missing_ok=False)
        pruned.append(rel)
    if args.prune_images:
        for path in sorted(case_repo.rglob("*")):
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                pruned.append(path.relative_to(case_repo).as_posix())
                path.unlink()
    for pattern in args.prune_globs:
        for path in sorted(case_repo.glob(pattern)):
            if path.is_file():
                rel = path.relative_to(case_repo).as_posix()
                if rel not in pruned:
                    pruned.append(rel)
                path.unlink()

    seed = git(["diff", "--no-color", parent, merge, "--", *test_files], repo_dir)
    fix = git(["diff", "--no-color", parent, merge, "--", *source_files], repo_dir)
    (case_dir / "seed.patch").write_text(seed, encoding="utf-8", newline="\n")
    (case_dir / "expected_fix.patch").write_text(fix, encoding="utf-8", newline="\n")
    (case_dir / "bug.md").write_text(args.bug.strip() + "\n", encoding="utf-8", newline="\n")

    meta = {
        "tier": 2,
        "category": args.category,
        "difficulty": args.difficulty,
        "target_file": source_files[0],
        "target_function": "",
        "test_paths": test_files,
        "test_targets": args.targets,
        "notes": args.notes or pr["title"],
    }
    (case_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n")
    origin = {
        "repo": args.repo,
        "pr": args.pr,
        "pr_url": pr["html_url"],
        "title": pr["title"],
        "merge_commit": merge,
        "parent_commit": parent,
        "test_files": test_files,
        "test_targets": args.targets,
        "source_files": source_files,
        "pruned": sorted(pruned),
        "test_command": "python -m pytest -q",
    }
    (case_dir / "origin.json").write_text(json.dumps(origin, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"built {args.case}")
    print(f"  parent={parent[:10]} merge={merge[:10]}")
    print(f"  tests={test_files}")
    print(f"  source={source_files}")


if __name__ == "__main__":
    main()
