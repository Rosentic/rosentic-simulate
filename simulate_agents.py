#!/usr/bin/env python3
"""
simulate_agents.py — Rosentic sales demo tool

Takes a real repo, finds PRs where a human bundled backend + frontend changes,
splits each into two synthetic branches (backend-only, frontend-only), then runs
Rosentic to show the conflicts that would arise if agents had done the work in parallel.

Usage:
    python simulate_agents.py /path/to/repo [--max-prs 20] [--keep-branches] [--format text]
"""

import argparse
import os
import re
import subprocess
import sys
import time


FRONTEND_EXTS = {".ts", ".tsx", ".js", ".jsx"}
BACKEND_EXTS = {".py", ".go", ".java", ".rb", ".rs"}

# Per-language test/config exclusions for backend files
BACKEND_EXCLUDE = {
    ".py": re.compile(
        r"(^|/)(test_|conftest|setup|manage)[^/]*\.py$"
        r"|_test\.py$"
        r"|/tests?/"
        r"|/migrations?/"
    ),
    ".go": re.compile(
        r"_test\.go$"
        r"|/testdata/"
        r"|/mock[s_]"
    ),
    ".java": re.compile(
        r"/test/"
        r"|/tests/"
        r"|Test\.java$"
        r"|Tests\.java$"
        r"|IT\.java$"
    ),
    ".rb": re.compile(
        r"_spec\.rb$"
        r"|_test\.rb$"
        r"|/spec/"
        r"|/test/"
        r"|/db/migrate/"
    ),
    ".rs": re.compile(
        r"/tests/"
        r"|/benches/"
        r"|#\[cfg\(test\)\]"
    ),
}

# Frontend test/config exclusions
FRONTEND_EXCLUDE = re.compile(
    r"\.(config|d)\.(ts|js)$"
    r"|\.test\.(ts|tsx|js|jsx)$"
    r"|\.spec\.(ts|tsx|js|jsx)$"
    r"|(^|/)jest\."
    r"|/__tests__/"
    r"|/node_modules/"
)

# Directory-based split patterns: (backend_dir_prefix, frontend_dir_prefix)
DIR_SPLITS = [
    ("backend/", "frontend/"),
    ("server/", "client/"),
    ("api/", "web/"),
    ("src/api/", "src/app/"),
    ("src/backend/", "src/frontend/"),
]

MAX_FILES_PER_COMMIT = 50
DETECT_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "detect.py")


def git(repo_path, *args):
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git", "-C", repo_path] + list(args),
        capture_output=True, text=True, timeout=30
    )
    return result.stdout.strip(), result.returncode


def detect_default_branch(repo_path):
    """Auto-detect the default branch (main or master)."""
    for branch in ["main", "master"]:
        _, rc = git(repo_path, "rev-parse", "--verify", branch)
        if rc == 0:
            return branch
    # Fallback: try origin/HEAD
    out, rc = git(repo_path, "symbolic-ref", "refs/remotes/origin/HEAD")
    if rc == 0 and out:
        return out.replace("refs/remotes/origin/", "")
    return "main"


def classify_files(files):
    """Split files into backend and frontend lists.

    Strategy 1: Extension-based — backend language (.py/.go/.java/.rb/.rs) vs frontend (.ts/.tsx/.js/.jsx)
    Strategy 2: Directory-based — backend/ vs frontend/, server/ vs client/, etc.

    Returns the split that produces the best (both sides non-empty) result.
    Extension-based is preferred when it works; directory-based is the fallback.
    """
    # Strategy 1: extension-based split
    backend_ext = []
    frontend_ext = []
    for f in files:
        ext = os.path.splitext(f)[1]
        if ext in BACKEND_EXTS:
            exclude = BACKEND_EXCLUDE.get(ext)
            if not exclude or not exclude.search(f):
                backend_ext.append(f)
        elif ext in FRONTEND_EXTS and not FRONTEND_EXCLUDE.search(f):
            frontend_ext.append(f)

    if backend_ext and frontend_ext:
        return backend_ext, frontend_ext

    # Strategy 2: directory-based split
    for be_dir, fe_dir in DIR_SPLITS:
        backend_dir = [f for f in files if f.startswith(be_dir)]
        frontend_dir = [f for f in files if f.startswith(fe_dir)]
        if backend_dir and frontend_dir:
            return backend_dir, frontend_dir

    return [], []


def find_qualifying_commits(repo_path, base_branch, max_prs, max_scan=500):
    """Find commits on the base branch that touch both backend and frontend files."""

    # First try merge commits
    out, _ = git(repo_path, "log", "--merges", "--first-parent", base_branch,
                 f"--max-count={max_scan}", "--format=%H")
    shas = [s for s in out.splitlines() if s]

    # If no merge commits (squash-merge repo), scan all first-parent commits
    if not shas:
        print("No merge commits found — scanning squash-merged commits...")
        out, _ = git(repo_path, "log", "--first-parent", base_branch,
                     f"--max-count={max_scan}", "--format=%H")
        shas = [s for s in out.splitlines() if s]

    if not shas:
        print(f"No commits found on {base_branch}.")
        return []

    print(f"Scanning {len(shas)} commits on {base_branch}...")
    qualifying = []

    for sha in shas:
        if len(qualifying) >= max_prs:
            break

        # Get changed files (diff against first parent for merge commits)
        out, rc = git(repo_path, "diff", "--name-only", f"{sha}~1", sha)
        if rc != 0:
            continue
        files = [f for f in out.splitlines() if f]

        if len(files) > MAX_FILES_PER_COMMIT or len(files) == 0:
            continue

        backend, frontend = classify_files(files)

        if backend and frontend:
            # Get commit message
            msg, _ = git(repo_path, "log", "-1", "--format=%s", sha)
            # Get parent
            parent, rc = git(repo_path, "rev-parse", f"{sha}~1")
            if rc != 0:
                continue

            qualifying.append({
                "sha": sha,
                "parent": parent,
                "message": msg,
                "backend": backend,
                "frontend": frontend,
            })

    return qualifying


def create_synthetic_branches(repo_path, qualifying):
    """Create sim/pr-N-backend and sim/pr-N-frontend branches."""
    created = []

    # Remember current branch to restore later
    original_branch, _ = git(repo_path, "rev-parse", "--abbrev-ref", "HEAD")

    for i, pr in enumerate(qualifying, 1):
        sha = pr["sha"]
        parent = pr["parent"]
        backend_branch = f"sim/pr-{i}-backend"
        frontend_branch = f"sim/pr-{i}-frontend"

        # Create backend branch
        git(repo_path, "checkout", parent, "--quiet")
        git(repo_path, "checkout", "-b", backend_branch)
        ok = _apply_files(repo_path, sha, pr["backend"])
        if ok:
            git(repo_path, "commit", "-m",
                f"sim: backend from {sha[:7]} — {pr['message'][:60]}",
                "--allow-empty")
        else:
            git(repo_path, "branch", "-D", backend_branch)
            git(repo_path, "checkout", parent, "--quiet")
            backend_branch = None

        # Create frontend branch
        git(repo_path, "checkout", parent, "--quiet")
        git(repo_path, "checkout", "-b", frontend_branch)
        ok = _apply_files(repo_path, sha, pr["frontend"])
        if ok:
            git(repo_path, "commit", "-m",
                f"sim: frontend from {sha[:7]} — {pr['message'][:60]}",
                "--allow-empty")
        else:
            git(repo_path, "branch", "-D", frontend_branch)
            git(repo_path, "checkout", parent, "--quiet")
            frontend_branch = None

        if backend_branch and frontend_branch:
            created.append({
                "index": i,
                "sha": sha,
                "message": pr["message"],
                "backend_branch": backend_branch,
                "frontend_branch": frontend_branch,
                "backend_files": pr["backend"],
                "frontend_files": pr["frontend"],
            })

    # Restore original branch
    git(repo_path, "checkout", original_branch or "main", "--quiet")

    return created


def _apply_files(repo_path, sha, files):
    """Apply specific file changes from a commit onto the current branch."""
    applied = False
    for f in files:
        # Check if the file exists at the source commit
        _, rc = git(repo_path, "cat-file", "-e", f"{sha}:{f}")
        if rc != 0:
            continue
        out, rc = git(repo_path, "checkout", sha, "--", f)
        if rc == 0:
            applied = True
    if applied:
        git(repo_path, "add", "-A")
    return applied


def cleanup_branches(repo_path):
    """Delete all sim/* branches."""
    out, _ = git(repo_path, "branch", "--list", "sim/*")
    branches = [b.strip().lstrip("* ") for b in out.splitlines() if b.strip()]
    for b in branches:
        git(repo_path, "branch", "-D", b)
    return len(branches)


def run_scan(repo_path, base_branch, fmt, sim_only=False):
    """Run detect.py scan-all and return output."""
    cmd = [
        sys.executable, DETECT_PY, "scan-all", repo_path,
        "--base", base_branch, "--format", fmt, "--all-branches", "--max-branches", "200"
    ]
    if sim_only:
        cmd.extend(["--branch-filter", "^sim/"])
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    return result.stdout, result.stderr, result.returncode


def main():
    parser = argparse.ArgumentParser(
        description="Simulate parallel agents on real repo PRs, then scan for conflicts."
    )
    parser.add_argument("repo_path", help="Path to the cloned git repository")
    parser.add_argument("--max-prs", type=int, default=20,
                        help="Max qualifying PRs to simulate (default: 20)")
    parser.add_argument("--keep-branches", action="store_true",
                        help="Keep sim/* branches after scan (default: delete)")
    parser.add_argument("--format", choices=["text", "json", "markdown", "report"],
                        default="text", help="Output format for Rosentic scan")
    parser.add_argument("--sim-only", action="store_true",
                        help="Only scan sim/* branches (exclude real branches from results)")
    args = parser.parse_args()

    repo_path = os.path.abspath(args.repo_path)
    if not os.path.isdir(os.path.join(repo_path, ".git")):
        print(f"Error: {repo_path} is not a git repository")
        sys.exit(1)

    base_branch = detect_default_branch(repo_path)
    print(f"Using base branch: {base_branch}\n")

    # Clean up any leftover sim branches from a previous run
    leftover = cleanup_branches(repo_path)
    if leftover:
        print(f"Cleaned up {leftover} leftover sim/* branches\n")

    # Step 1: Find qualifying commits
    print("=" * 60)
    print("STEP 1: Finding full-stack PRs (backend + frontend)")
    print("=" * 60)
    qualifying = find_qualifying_commits(repo_path, base_branch, args.max_prs)

    if not qualifying:
        print("\nNo qualifying PRs found (need commits touching both backend and frontend files)")
        print("  Backend: .py, .go, .java, .rb, .rs  |  Frontend: .ts, .tsx, .js, .jsx")
        print("  Also checks directory splits: backend/ vs frontend/, server/ vs client/, etc.")
        sys.exit(0)

    print(f"\nFound {len(qualifying)} qualifying PRs:\n")
    for i, pr in enumerate(qualifying, 1):
        print(f"  PR {i}: {pr['sha'][:7]} \"{pr['message'][:70]}\"")
        print(f"    Backend:  {', '.join(pr['backend'][:3])}" +
              (f" (+{len(pr['backend'])-3} more)" if len(pr['backend']) > 3 else ""))
        print(f"    Frontend: {', '.join(pr['frontend'][:3])}" +
              (f" (+{len(pr['frontend'])-3} more)" if len(pr['frontend']) > 3 else ""))

    # Step 2: Create synthetic branches
    print(f"\n{'=' * 60}")
    print("STEP 2: Creating synthetic agent branches")
    print("=" * 60)
    created = create_synthetic_branches(repo_path, qualifying)
    print(f"\nCreated {len(created)} branch pairs:")
    for c in created:
        print(f"  {c['backend_branch']} <> {c['frontend_branch']}")

    if not created:
        print("\nFailed to create any synthetic branches.")
        sys.exit(1)

    # Step 3: Run Rosentic scan
    print(f"\n{'=' * 60}")
    print("STEP 3: Running Rosentic scan")
    print("=" * 60)
    start = time.time()
    stdout, stderr, rc = run_scan(repo_path, base_branch, args.format, sim_only=args.sim_only)
    elapsed = time.time() - start

    print(f"\nScan completed in {elapsed:.1f}s\n")
    if stdout:
        print(stdout)
    if stderr:
        # Only print stderr if it looks like real errors, not debug noise
        err_lines = [l for l in stderr.splitlines()
                     if not l.startswith("[") and "warning" not in l.lower()]
        if err_lines:
            print("\n".join(err_lines), file=sys.stderr)

    # Step 4: Summary
    print(f"\n{'=' * 60}")
    print("SUMMARY")
    print("=" * 60)

    # Count total conflicts from the scan output
    sim_conflicts = 0
    for line in stdout.splitlines():
        m = re.search(r"(\d+)\s+conflict\(s\)", line)
        if m:
            sim_conflicts = int(m.group(1))
            break

    print(f"  Full-stack PRs scanned: {len(qualifying)}")
    print(f"  Synthetic branch pairs created: {len(created)}")
    print(f"  Conflict signals detected: {sim_conflicts}")
    if sim_conflicts > 0:
        print(f"\n  {sim_conflicts} contract breaks found. If these PRs had been split")
        print(f"  across parallel agents, Rosentic would have caught them before merge.")
    else:
        print(f"\n  No breaking contracts detected in these PRs.")
        print(f"  The backend/frontend changes were coordinated but didn't break APIs.")

    # Cleanup
    if not args.keep_branches:
        cleaned = cleanup_branches(repo_path)
        print(f"\n  Cleaned up {cleaned} sim/* branches")
    else:
        print(f"\n  Kept sim/* branches for inspection (use --keep-branches to toggle)")


if __name__ == "__main__":
    main()
