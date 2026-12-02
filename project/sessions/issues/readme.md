# Issue populator

Creates a deliverable's predefined GitHub issues on every student fork of
the course repository (`course-dprep/Project-TikTok-Spring-2027`), so each
team gets the same checklist without doing it fork by fork.

## Files

| File | What it is |
| --- | --- |
| `populate.py` | The populator. Also imported by the grading scripts in `project/deliverables/*/grading/`. |
| `deliverable-1.json` | Deliverable 1 (team): README, folder structure, Quarto summary, data download, `AI.md`, `.gitignore`. |
| `deliverable-2.json` | Deliverable 2 (individual): one "Inspect and analyze" issue per TikTok dataset. |
| `deliverable-3.json` | Deliverable 3 (individual + team): **still a placeholder**, to be filled in. |
| `deliverable-4.json` | Deliverable 4 (team): SQLite import, regression, final report, full automation, final README. |
| `.env` | Your GitHub token (git-ignored, never commit). |

Deliverables 1, 2 and 4 hold the exact issue texts that were posted to the
student forks. The grading scripts in `project/deliverables/` read the matching
`deliverable-N.json` to check which assignment issues each fork has.

## Setup

```bash
pip install requests colorama
```

`.env` in this folder:

```
GITHUB_TOKEN=ghp_your_token_here
```

The token needs `public_repo` scope to create issues. `--dry-run` works
without one.

## Usage

```bash
python populate.py --deliverable 4 --dry-run                # preview on every fork
python populate.py --deliverable 4 --fork-user krolabola    # test on ONE fork only
python populate.py --deliverable 4                          # create on every fork
```

| Flag | Default | Description |
| --- | --- | --- |
| `--deliverable N` | — | Use `deliverable-N.json` from this folder. |
| `--data-file PATH` | — | Use any other template file instead of `--deliverable`. |
| `--fork-user USER` | off | Test mode: only the fork owned by `USER` is read or changed. |
| `--owner` | `course-dprep` | Owner of the base repository. |
| `--repo` | `Project-TikTok-Spring-2027` | Name of the base repository. |
| `--token` | `$GITHUB_TOKEN` / `$GH_TOKEN` | GitHub token. |
| `--dry-run` | off | Show what would be created without creating anything. |

## How it behaves

- Lists every fork of the base repo and skips forks with issues disabled.
- Compares titles (case- and whitespace-insensitive) with the fork's existing
  issues and only creates the missing ones, so it is safe to re-run, for
  example after new forks appear.
- Labels are only attached if they already exist on the fork. Creating a
  label needs push access, so missing labels are skipped and reported.

## Issue file format

Each `deliverable-N.json` is a list of issues (run it with `--deliverable N`):

```json
[
  {
    "title": "Add a project README",
    "body": "Markdown body, task lists allowed...",
    "labels": ["documentation"]
  }
]
```

Titles must be unique across deliverables, because the title is how the
populator recognises an issue that already exists.
