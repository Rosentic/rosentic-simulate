# Rosentic Simulate

**See what happens when AI coding agents split your PRs.**

Takes a real repo, finds commits where a human bundled backend + frontend changes in a single PR, splits each into two synthetic branches (backend-only, frontend-only), then runs [Rosentic](https://github.com/Rosentic/rosentic-action) to show the cross-branch conflicts that would arise if agents had done the work in parallel.

## Why

When AI coding agents work in parallel, they don't coordinate. Agent A changes a Python API endpoint. Agent B builds a TypeScript frontend against the old contract. Both branches pass CI. Both merge cleanly. The app breaks at runtime.

This tool replays your real commit history to show how often that would happen in your repo.

## Requirements

- Python 3.10+
- Git
- [Rosentic engine](https://github.com/Rosentic/rosentic-action) (`detect.py`) in the same directory

## Setup

```bash
git clone https://github.com/Rosentic/rosentic-simulate.git
cd rosentic-simulate

# Copy detect.py from the Rosentic engine repo
cp /path/to/rosentic/detect.py .
```

## Usage

```bash
# Clone a repo you want to analyze (full clone, all branches)
git clone --no-single-branch https://github.com/org/repo.git ~/repos/repo

# Run the simulation
python simulate_agents.py ~/repos/repo
```

### Options

```
python simulate_agents.py /path/to/repo [OPTIONS]

  --max-prs N        Max qualifying PRs to simulate (default: 20)
  --format FORMAT    Output format: text, json, markdown, report (default: text)
  --keep-branches    Keep sim/* branches after scan for inspection
  --sim-only         Only scan sim/* branches against each other
```

### Examples

```bash
# Scan up to 10 PRs, generate an HTML report
python simulate_agents.py ~/repos/sentry --max-prs 10 --format report

# Keep branches for manual inspection
python simulate_agents.py ~/repos/myrepo --keep-branches

# Only show conflicts between simulated branches (not real branches)
python simulate_agents.py ~/repos/myrepo --sim-only
```

## How It Works

1. **Find full-stack PRs** — Scans merge commits (or squash-merged commits) on the default branch for commits that touch both `.py` backend files and `.ts`/`.tsx`/`.js`/`.jsx` frontend files.

2. **Create synthetic branches** — For each qualifying commit, creates two branches from the parent:
   - `sim/pr-N-backend` — only the Python file changes
   - `sim/pr-N-frontend` — only the TypeScript/JavaScript file changes

3. **Run Rosentic scan** — Runs `detect.py scan-all` across all synthetic branches to find cross-branch compatibility conflicts (signature mismatches, API contract breaks, typed contract violations).

4. **Report results** — Prints a summary showing how many conflicts would have occurred if agents had worked in parallel.

5. **Clean up** — Deletes all `sim/*` branches (unless `--keep-branches` is set).

## Sample Output

```
Using base branch: main

============================================================
STEP 1: Finding full-stack PRs (backend + frontend)
============================================================
Scanning 312 commits on main...

Found 15 qualifying PRs:

  PR 1: a3f7c21 "Add shipping address to order endpoint"
    Backend:  backend/main.py, backend/models.py
    Frontend: frontend/api.ts, frontend/components/OrderForm.tsx

  PR 2: 9e1b4d8 "Refactor user authentication flow"
    Backend:  auth/service.py, auth/middleware.py
    Frontend: src/hooks/useAuth.ts

============================================================
STEP 2: Creating synthetic agent branches
============================================================

Created 15 branch pairs:
  sim/pr-1-backend <> sim/pr-1-frontend
  sim/pr-2-backend <> sim/pr-2-frontend
  ...

============================================================
STEP 3: Running Rosentic scan
============================================================

Scan completed in 4.2s

CONFLICT MATRIX (30 branches, 435 pairs, base: main)
...
47 conflict(s) across 18 pair(s)

============================================================
SUMMARY
============================================================
  Full-stack PRs scanned: 15
  Synthetic branch pairs created: 15
  Conflict signals detected: 47

  47 contract breaks found. If these PRs had been split
  across parallel agents, Rosentic would have caught them before merge.

  Cleaned up 30 sim/* branches
```

## What Qualifies as a PR

A commit qualifies if it:
- Is a merge commit (or squash-merged commit) on the default branch
- Touches at least one `.py` file (excluding tests, migrations, config)
- Touches at least one `.ts`/`.tsx`/`.js`/`.jsx` file (excluding tests, config, type defs)
- Changes fewer than 50 files total

## Cloning Tips

Always do a full clone with all branches:

```bash
# Large repos (>5K files)
git clone --no-single-branch https://github.com/org/repo.git ~/repos/repo

# Smaller repos (faster, skips blob history)
git clone --filter=blob:none --no-single-branch https://github.com/org/repo.git ~/repos/repo
```

Never use `--depth 1` — it breaks merge-base detection and causes false positives.

## License

MIT
