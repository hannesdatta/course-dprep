# Deliverable 3 - grading data collector

Deliverable 3 is **week 4**: individual work (10%) + team work (15%)
combined, per `syllabus/project/grading.qmd`'s "Week 4 rubric". Two
scripts, run in order:

- `collect_grading_data.py` gathers everything needed to grade it from
  every fork of the course template repo, and writes `summary.json` /
  `summary.csv` / `individuals.csv`. It is **read-only** on GitHub: it
  clones repos and reads the API, but never creates, edits, or closes
  anything.
- `build_grading_xlsx.py` reads that `summary.json` and builds
  `dprep-deliverable-3-grading.xlsx`. It never touches GitHub or git.

## Why individual *and* team data

Per the [workplan](../../../syllabus/project/workplan.qmd), week 4 is:

- **Individual**: review a peer's PR, update `README.md`, apply a
  tutorial-based code improvement (loop / regex / interpolation), check out
  *another* team member's branch and push updates, confirm the Makefile
  still runs.
- **Team**: hold an integration session, merge all relevant PRs, resolve
  conflicts, merge one stable version to `main`, close related issues.

So grading needs a row **per fork** (team criteria) and a row **per
student** (individual criteria) - unlike deliverable 1/4's pure per-fork
model or deliverable 2's pure per-branch model.

### Individual detection is PR-API-driven, not branch-driven

Once a PR is merged, teams typically delete its branch - the *desired*
outcome for this week's integration step. A branch-existence check would
silently lose exactly the individuals it should be crediting. So
`collect_individuals()` builds each individual's record from the GitHub PR
API (`/pulls/{n}/commits`, `/pulls/{n}/files`, `/pulls/{n}/reviews`), which
still has the full commit list and diff regardless of whether the branch
survives.

**These are all best-effort signals for a human grader, not verdicts** -
especially:

- The loop/regex/interpolation "tutorial pattern" hints are a regex over
  added lines in `.R`/`.Rmd`/`.qmd` diffs - they detect *presence*, not
  quality.
- "Direct-to-main commits" are non-merge commits on the default branch
  whose SHA doesn't appear in any PR's commit list, counted only from the
  earliest PR commit onward (so the template's own setup history is never
  flagged). A squash- or rebase-merged PR would also produce new SHAs not
  in the original PR commit list - watch for that if the team's repo uses
  either merge strategy instead of a regular merge commit.
- The same person can appear as more than one "individual" if their git
  commit email doesn't match their GitHub login, or if they used more than
  one GitHub account - identities are not merged across a commit email and
  a review's GitHub login unless a PR ties the two together.

## What it produces

```
deliverable 3/
  grading/
    collect_grading_data.py
    build_grading_xlsx.py
    dprep-deliverable-3-grading.xlsx  <- Overview + Individuals + Grading rubric + one sheet per repository
    summary.csv            <- fork-level Overview rows, as CSV
    summary.json           <- "summary" (fork rows) + "individuals" (flat rows) + "forks" (full nested detail)
    individuals.csv         <- one row per individual, as CSV
  student_repos/           <- created next to grading/ (git-ignored)
    <login>/                <- full clone of that team's fork
      grading_data.json    <- per-fork git history + issues/PRs/reviews + individuals
    ...
```

### `dprep-deliverable-3-grading.xlsx`

- **Overview** - one row per fork (team-level columns), frozen header, auto-filter.
- **Individuals** - one row per individual (flattened), frozen header, auto-filter.
- **Grading rubric** - one column **per individual**, grouped by fork:
  - *Project management (individual)*, *Coding (individual)*,
    *Versioning (individual)* - one cell per student, each with
    auto-detected reference items (reviewed a peer's PR, own PR present,
    README touched, loop/regex/interpolation detected, updated a
    teammate's branch, issue reference mentioned, possible direct-to-main
    commits) and a manual `Fail`/`Sufficient`/`Good`/`Very good` score row.
  - *Project management (team)*, *Automation (team)* - graded **once per
    fork** and shown as a single cell **merged across that fork's student
    columns** (every teammate shares the same team-level grade), with
    auto-detected reference items (PRs merged, issues closed, Makefile
    present) and a manual score row.
  - **Overall score (/100)** per student = their own 3 individual scores
    (`Fail`=5, `Sufficient`=10, `Good`=15, `Very good`=20 each) + their
    fork's 2 (shared) team scores, colour-scaled red -> green.
  - A fork with zero detected individuals (no PRs yet) has no columns in
    this sheet - check the Overview sheet for those.
- One sheet **per repository** with an Individuals table (raw signals),
  authors, branches, every commit, every issue, pull requests (with
  reviewers), the key-metrics list, and commit charts.

Needs `openpyxl` (`pip install openpyxl`) for `build_grading_xlsx.py` only.

**If the xlsx file is open in Excel** when `build_grading_xlsx.py` runs it
can't be overwritten - the script waits, retries, then writes a
`-<timestamp>`-suffixed copy instead.

## Usage

From this folder:

```bash
python collect_grading_data.py --dry-run     # list the forks, do nothing else
python collect_grading_data.py --test        # only the test student (krolabola)
python collect_grading_data.py --fork-user alice --fork-user bob
python collect_grading_data.py               # every fork
python collect_grading_data.py --skip-clone  # reuse existing clones, refresh issue/PR data only
python build_grading_xlsx.py                 # then build the workbook from summary.json
```

| Flag (`collect_grading_data.py`) | Default | Description |
| --- | --- | --- |
| `--owner` | `course-dprep` | Owner of the base repo whose forks are graded. |
| `--repo` | `Project-TikTok-Spring-2027` | Base repo name. |
| `--data-file` | `../issues_data.json` | Assignment issue templates to cross-check against. |
| `--repos-dir` | `../student_repos` | Where forks are cloned. |
| `--out-dir` | this folder | Where the outputs are written. |
| `--fork-user` | (all) | Restrict to a GitHub login; repeatable. |
| `--test` | off | Shortcut for `--fork-user krolabola` (the test student). |
| `--token` | `$GITHUB_TOKEN` / `$GH_TOKEN` | GitHub token. |
| `--limit` | (none) | Only process the first N forks. |
| `--skip-clone` | off | Don't clone/fetch; use existing clones. |
| `--skip-git` | off | Don't read git history (also skips individuals). |
| `--skip-issues` | off | Don't query the issues/PR/review API. |
| `--skip-scan` | off | Don't scan the working tree for the Makefile check. |
| `--skip-individuals` | off | Don't compute per-individual signals (faster, team data only). |
| `--dry-run` | off | List forks and stop. |

| Flag (`build_grading_xlsx.py`) | Default | Description |
| --- | --- | --- |
| `--summary-file` | `summary.json` (this folder) | The file written by `collect_grading_data.py`. |
| `--out-dir` | this folder | Where `dprep-deliverable-3-grading.xlsx` is written. |

## Setup

`pip install requests colorama openpyxl` and a GitHub token via
`GITHUB_TOKEN` / `GH_TOKEN`, `--token`, or the `.env` next to
`../../populate.py`. The token is needed for issue/PR/review data (one
extra API call per PR for commits, files, and reviews each) and to lift the
anonymous rate limit; cloning public forks works without one. `git` must be
on `PATH`.

`../student_repos/` and the generated output files are git-ignored via
`deliverable 3/.gitignore`.
