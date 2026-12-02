#!/usr/bin/env python3
"""Deliverable 3 grading-data collector.

Deliverable 3 is week 4: **individual work (10%) + team work (15%)**
combined, unlike deliverable 1/4's pure team model or deliverable 2's pure
per-branch model. Per the workplan:

- Individual: review a peer's pull request, update ``README.md``, apply a
  tutorial-based code improvement (loop / regex / interpolation), check out
  *another* team member's branch and push updates, confirm the Makefile
  still runs.
- Team: hold an integration session, merge all relevant PRs, resolve
  conflicts, merge one stable version to ``main``, close related issues.

So this script collects both levels from the same fork clone:

  1. Clones the fork with its FULL git history and all branches into
     ``../student_repos/<login>/`` (a sibling of this ``grading/`` folder),
     or fetches it if it is already there.
  2. Extracts the fork-wide git history (every commit on every branch).
  3. Pulls the fork's issues and pull requests from the GitHub API,
     including **PR reviews** (who reviewed what, and with what verdict).
  4. Scans the checked-out working tree for a root ``Makefile``
     (presence only - whether it actually "runs reliably" needs a human).
  5. Builds one record **per individual**: which branch(es) they created vs.
     merely pushed updates to (i.e. checked out a teammate's branch), commits
     that went directly to ``main`` instead of through a branch/PR, whether
     they touched ``README.md``, a best-effort regex hint for loop / regex /
     string-interpolation code additions, whether their commits/PR reference
     an issue, their own PR (if any), and which PRs (not their own) they left
     a review on.
  6. Writes ``../student_repos/<login>/grading_data.json`` per fork and
     combined ``summary.json`` / ``summary.csv`` (one row per fork) +
     ``individuals.json`` / ``individuals.csv`` (one row per individual) in
     this folder.

The individual-level signals are **hints for a human grader, not verdicts** -
especially the tutorial-pattern and direct-to-main checks, which are regex-
and set-difference-based heuristics that can be wrong at the edges.

The assignment issues are read from ``../issues_data.json`` so the summary
can report, per fork, which of the deliverable's issues exist / are open /
closed / have been touched.

This script never touches the xlsx workbook - run ``build_grading_xlsx.py``
afterwards to turn ``summary.json`` / ``individuals.json`` into
``dprep-deliverable-3-grading.xlsx``.

This is a wrapper around the shared base code in ``../../populate.py``
(session handling, fork listing, pagination, rate limiting, colour
output). It only ever reads from GitHub and the local clone - it never
creates, edits, or closes anything.

Usage (from this folder):

    python collect_grading_data.py --dry-run             # list forks, do nothing
    python collect_grading_data.py --test                # only the test student (krolabola)
    python collect_grading_data.py --fork-user alice --fork-user bob
    python collect_grading_data.py                       # every fork
    python collect_grading_data.py --skip-clone           # refresh issue data only
    python build_grading_xlsx.py                          # then build the workbook

A GitHub token (``GITHUB_TOKEN`` / ``GH_TOKEN`` env var, or ``.env`` next to
``populate.py``, or ``--token``) is needed for the issue/PR/review data and
to avoid low anonymous rate limits. Cloning public forks works without one.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter

# The shared base code (populate.py) lives two directories up, at the top
# level of projectmanager/, outside the per-deliverable folders.
# populate.py lives in project/sessions/issues/.
BASE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "sessions", "issues")
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import populate  # noqa: E402

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DELIVERABLE_DIR = os.path.dirname(SCRIPT_DIR)
DEFAULT_DATA_FILE = os.path.join(BASE_DIR, "deliverable-3.json")
DEFAULT_REPOS_DIR = os.path.join(DELIVERABLE_DIR, "student_repos")
DEFAULT_TEST_FORK_USER = "krolabola"
DELIVERABLE_LABEL = "deliverable 3"

BOT_LOGINS = {"github-actions[bot]", "dependabot[bot]", "web-flow"}
UNIT = "\x1f"   # between fields of one commit
REC = "\x1e"    # before each commit record


# --------------------------------------------------------------------------- git

def _git(args: list[str], cwd: str | None = None, check: bool = True) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    proc = subprocess.run(
        ["git", *args], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} -> {proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def clone_or_update(fork: dict, repos_dir: str) -> tuple[str, str]:
    """Clone the fork (full history, all branches) or fetch it if present.

    Returns (path, action) where action is 'cloned', 'updated', or 'reused'.
    """
    login = fork["owner"]["login"]
    dest = os.path.join(repos_dir, login)
    git_dir = os.path.join(dest, ".git")

    if os.path.isdir(git_dir):
        try:
            _git(["fetch", "--all", "--prune", "--tags", "--force"], cwd=dest)
            # Bring the working tree in sync with the fork's default branch
            # tip so the file-system scan below reflects the final merged
            # state, not whatever the previous run happened to leave behind.
            _git(["reset", "--hard", "@{upstream}"], cwd=dest, check=False)
            return dest, "updated"
        except RuntimeError as exc:
            print(populate.warn(f"    fetch failed, reusing existing clone: {exc}"))
            return dest, "reused"

    os.makedirs(repos_dir, exist_ok=True)
    # Default clone already retrieves every branch as a remote-tracking ref;
    # --no-single-branch is explicit about that. No --depth => full history.
    _git(["clone", "--no-single-branch", fork["clone_url"], dest])
    _git(["config", "core.longpaths", "true"], cwd=dest, check=False)
    _git(["fetch", "--all", "--prune", "--tags", "--force"], cwd=dest)
    return dest, "cloned"


def has_readme(path: str) -> bool:
    """True if a top-level ``README.md`` exists in the clone (case-insensitive)."""
    try:
        return any(name.lower() == "readme.md" for name in os.listdir(path))
    except OSError:
        return False


def classify_commit(subject: str, is_merge: bool) -> str:
    if is_merge:
        return "merge"
    s = re.sub(r"^\W+", "", subject.strip().lower())
    words = set(s.split())
    table = [
        ("feature", ("feat", "feature", "add", "added", "implement", "implemented",
                     "create", "created", "new", "support")),
        ("fix", ("fix", "fixed", "fixes", "bug", "bugfix", "hotfix", "patch",
                 "resolve", "resolved", "correct", "corrected")),
        ("docs", ("doc", "docs", "readme", "documentation", "comment", "comments",
                  "typo", "wording")),
        ("refactor", ("refactor", "refactored", "cleanup", "rename", "renamed",
                      "restructure", "reorg", "tidy", "format", "lint")),
        ("test", ("test", "tests", "testing", "spec", "specs")),
        ("chore", ("chore", "wip", "update", "updated", "bump", "config", "setup",
                   "init", "initial", "misc", "gitignore", "merge")),
    ]
    for kind, keys in table:
        if s.startswith(keys) or words & set(keys):
            return kind
    return "other"


def collect_git(dest: str, default_branch: str) -> dict:
    """Walk every commit on every branch and summarise the history."""
    fmt = REC + UNIT.join(["%H", "%an", "%ae", "%aI", "%cI", "%P", "%D", "%s"])
    raw = _git(
        ["log", "--all", "--no-color", "--date-order", "--numstat",
         f"--pretty=format:{fmt}"],
        cwd=dest,
    )

    commits: list[dict] = []
    for record in raw.split(REC):
        record = record.strip("\n")
        if not record:
            continue
        lines = record.split("\n")
        fields = lines[0].split(UNIT)
        if len(fields) < 8:
            continue
        h, an, ae, authored, committed, parents, refs, subject = fields[:8]

        files = ins = dels = 0
        for ln in lines[1:]:
            parts = ln.split("\t")
            if len(parts) != 3:
                continue
            add, rem, _ = parts
            files += 1
            ins += 0 if add.strip() in ("", "-") else int(add)
            dels += 0 if rem.strip() in ("", "-") else int(rem)

        is_merge = len(parents.split()) > 1
        commits.append({
            "hash": h,
            "author_name": an,
            "author_email": ae.lower(),
            "authored_at": authored,
            "committed_at": committed,
            "is_merge": is_merge,
            "refs": [r.strip() for r in refs.split(",") if r.strip()],
            "subject": subject,
            "files_changed": files,
            "insertions": ins,
            "deletions": dels,
            "kind": classify_commit(subject, is_merge),
        })

    # Branches (local + remote-tracking). Skip symbolic refs - that is the
    # origin/HEAD pointer, which git prints as a bare remote name.
    branch_out = _git(
        ["for-each-ref", "--format=%(refname:short)\t%(symref)",
         "refs/heads", "refs/remotes"],
        cwd=dest, check=False,
    )
    branches = []
    for line in branch_out.splitlines():
        name, _, symref = line.partition("\t")
        name = name.strip()
        if not name or symref.strip() or name.endswith("/HEAD"):
            continue
        branches.append(name)
    branches = sorted(set(branches))
    leaf = lambda b: b.split("/")[-1]  # noqa: E731
    common = {default_branch, "main", "master", "HEAD"}

    # Extra branches need a *full* ref (e.g. "origin/alice-branch") to be
    # usable in `git log X..Y` - a bare clone only checks out the default
    # branch locally, everything else lives as a remote-tracking ref.
    branch_refs: dict[str, str] = {}
    for b in branches:
        lf = leaf(b)
        if lf in common:
            continue
        if lf not in branch_refs or b.startswith("origin/"):
            branch_refs[lf] = b
    extra_branches = sorted(branch_refs)

    authors: dict[str, dict] = {}
    for c in commits:
        a = authors.setdefault(
            c["author_email"],
            {"name": c["author_name"], "commits": 0, "insertions": 0, "deletions": 0},
        )
        a["commits"] += 1
        a["insertions"] += c["insertions"]
        a["deletions"] += c["deletions"]
    active_days = sorted({c["authored_at"][:10] for c in commits if c["authored_at"]})
    dates = [c["authored_at"] for c in commits if c["authored_at"]]

    return {
        "total_commits": len(commits),
        "merge_commits": sum(1 for c in commits if c["is_merge"]),
        "kinds": dict(Counter(c["kind"] for c in commits)),
        "authors": authors,
        "distinct_authors": len(authors),
        "active_days": len(active_days),
        "first_commit": min(dates) if dates else None,
        "last_commit": max(dates) if dates else None,
        "total_insertions": sum(c["insertions"] for c in commits),
        "total_deletions": sum(c["deletions"] for c in commits),
        "branches": branches,
        "extra_branches": extra_branches,
        "branch_refs": branch_refs,
        "commits": commits,
    }


# --------------------------------------------------------------------- repo scan

_SKIP_DIRS = {".git", ".Rproj.user", "node_modules", "renv/library", "__pycache__"}


def scan_repo(dest: str) -> dict:
    """Presence check for the team's integrated Makefile on the final merged
    state. Whether it actually "runs reliably" (the rubric's own wording)
    still needs a human to run it - this only tells you it exists."""
    for _root, dirs, files in os.walk(dest):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".git")]
        if any(name.lower() == "makefile" for name in files):
            return {"makefile_present": True}
    return {"makefile_present": False}


# ------------------------------------------------------------------ individuals

# Week 4's individual criteria are graded per *person*, not per branch: a
# student's own branch (created in week 3) plus any teammate branch they
# "checked out ... made changes, pushed updates" to per the workplan.
#
# Individual detection is driven entirely by the GitHub PR API (commits,
# changed files, reviews) rather than the local git branches: once a PR is
# merged the team typically deletes its branch (the *desired* outcome for
# this week's integration step), so a branch-existence check would silently
# lose exactly the individuals it should be crediting. The PR API still has
# the full commit list and diff regardless of whether the branch survives.
# These are all best-effort signals for a human grader, not verdicts.

_LOOP_PATTERN = re.compile(r"\b(for|while|repeat)\s*\(", re.IGNORECASE)
_REGEX_PATTERN = re.compile(
    r"\b(grepl|gsub|sub|regmatches|str_detect|str_replace|str_replace_all|"
    r"str_extract|str_extract_all|regexpr|gregexpr)\s*\(",
    re.IGNORECASE,
)
_INTERP_PATTERN = re.compile(r"\b(glue|sprintf|paste0|paste)\s*\(", re.IGNORECASE)
_ISSUE_REF_PATTERN = re.compile(r"#\d+")
_CODE_EXTS = {".r", ".rmd", ".qmd"}


def _added_lines(patch: str) -> str:
    return "\n".join(
        ln[1:] for ln in (patch or "").splitlines()
        if ln.startswith("+") and not ln.startswith("+++")
    )


def direct_to_main_commits(dest: str, default_branch: str, pr_items: list[dict]) -> list[dict]:
    """Non-merge commits on the default branch that were never part of any
    PR - a proxy for "committed directly to main" - counted only from the
    earliest PR commit onward, so the template's own setup history (which
    predates any branching) is never flagged. Sourced from the PR API's own
    commit SHAs, so it still works even after a PR's branch is deleted."""
    all_pr_hashes: set[str] = set()
    earliest = None
    for pr in pr_items:
        for c in pr.get("commits", []):
            all_pr_hashes.add(c["sha"])
            if c.get("authored_at") and (earliest is None or c["authored_at"] < earliest):
                earliest = c["authored_at"]
    if earliest is None:
        return []  # no PRs yet - nothing to compare against

    fmt = REC + UNIT.join(["%H", "%an", "%ae", "%aI", "%s"])
    raw = _git(["log", default_branch, "--no-merges", "--no-color",
                f"--since={earliest}", f"--pretty=format:{fmt}"], cwd=dest, check=False)
    direct: list[dict] = []
    for record in raw.split(REC):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(UNIT)
        if len(fields) < 5:
            continue
        h, an, ae, authored, subject = fields[:5]
        if h in all_pr_hashes:
            continue
        direct.append({
            "hash": h, "author_name": an, "author_email": ae.lower(),
            "authored_at": authored, "subject": subject,
        })
    return direct


def collect_individuals(dest: str, default_branch: str, pr_items: list[dict]) -> list[dict]:
    """One record per distinct commit author across all PRs (or who
    committed straight to main) in this fork - the unit the week 4
    individual criteria (Project management / Coding / Versioning) are
    graded against."""
    # A commit's GitHub-linked login (when its git email matches a verified
    # GitHub account) is the one thing that reliably ties an email-only
    # identity - e.g. a direct-to-main commit, which git log can only ever
    # give us a raw email/name for - back to the login-keyed identity built
    # from that same person's PR commits.
    email_to_login: dict[str, str] = {}
    for pr in pr_items:
        for c in pr.get("commits", []):
            email = (c.get("author_email") or "").lower()
            login = c.get("author_login")
            if email and login:
                email_to_login.setdefault(email, login)

    individuals: dict[str, dict] = {}

    def _key(login: str | None, email: str | None) -> str:
        email = (email or "").lower()
        if not login and email:
            login = email_to_login.get(email)
        if login:
            return f"login:{login.lower()}"
        return email or "unknown"

    def _get(key: str, name: str) -> dict:
        return individuals.setdefault(key, {
            "key": key, "name": name,
            "branches_created": [], "branches_updated": [],
            "commits_own_branch": 0, "commits_other_branches": 0,
            "readme_touched": False, "issue_ref_mentioned": False,
            "own_prs": [], "reviewed_prs": [],
            "direct_to_main_commits": 0,
            "tutorial": {"loop": False, "regex": False, "interpolation": False},
        })

    for pr in pr_items:
        commits = pr.get("commits", [])
        if not commits:
            continue
        counts: Counter = Counter()
        key_of: dict[str, str] = {}
        for c in commits:
            k = _key(c.get("author_login"), c.get("author_email"))
            key_of.setdefault(k, k)
            _get(k, c.get("author_login") or c.get("author_name") or k)
            counts[k] += 1
        creator_key = counts.most_common(1)[0][0]

        files = pr.get("files", [])
        readme_touched = any(os.path.basename(f["filename"]).lower() == "readme.md" for f in files)
        loop = regex = interp = False
        for f in files:
            if os.path.splitext(f["filename"])[1].lower() not in _CODE_EXTS:
                continue
            added = _added_lines(f.get("patch", ""))
            loop = loop or bool(_LOOP_PATTERN.search(added))
            regex = regex or bool(_REGEX_PATTERN.search(added))
            interp = interp or bool(_INTERP_PATTERN.search(added))
        issue_ref = bool(_ISSUE_REF_PATTERN.search(pr.get("title") or "")) or any(
            _ISSUE_REF_PATTERN.search(c.get("message") or "") for c in commits
        )

        for k, cnt in counts.items():
            ind = individuals[k]
            if k == creator_key:
                ind["branches_created"].append(pr["head"])
                ind["commits_own_branch"] += cnt
                ind["own_prs"].append({
                    "number": pr["number"], "state": pr["state"],
                    "merged": bool(pr.get("merged_at")), "user": pr.get("user"),
                })
            else:
                ind["branches_updated"].append(pr["head"])
                ind["commits_other_branches"] += cnt
            ind["readme_touched"] = ind["readme_touched"] or readme_touched
            ind["issue_ref_mentioned"] = ind["issue_ref_mentioned"] or issue_ref
            ind["tutorial"]["loop"] = ind["tutorial"]["loop"] or loop
            ind["tutorial"]["regex"] = ind["tutorial"]["regex"] or regex
            ind["tutorial"]["interpolation"] = ind["tutorial"]["interpolation"] or interp

    # PR reviews: attribute to the reviewer's GitHub login directly (a
    # review is always tied to a GitHub account, unlike a commit).
    for pr in pr_items:
        pr_author = (pr.get("user") or "").lower()
        for rv in pr.get("reviews", []):
            login = (rv.get("login") or "").lower()
            if not login or login == pr_author:
                continue  # can't review your own PR
            ind = _get(_key(login, None), rv.get("login"))
            if pr["number"] not in ind["reviewed_prs"]:
                ind["reviewed_prs"].append(pr["number"])

    for c in direct_to_main_commits(dest, default_branch, pr_items):
        if not c["author_email"]:
            continue
        k = _key(None, c["author_email"])
        ind = _get(k, c["author_name"])
        ind["direct_to_main_commits"] += 1

    return sorted(individuals.values(), key=lambda i: i["name"].lower())


# ------------------------------------------------------------------------- issues

_CHECK_DONE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.M)
_CHECK_TODO = re.compile(r"^\s*[-*]\s+\[ \]\s+", re.M)


def _checkboxes(body: str) -> dict:
    body = body or ""
    done = len(_CHECK_DONE.findall(body))
    todo = len(_CHECK_TODO.findall(body))
    return {"done": done, "total": done + todo}


def collect_issues(
    session, owner: str, repo: str, templates, base_owner: str
) -> tuple[dict, list[dict]]:
    """Return (issue summary, per-assignment-issue rows)."""
    api = populate.GITHUB_API
    issues = populate.get_open_and_closed_issues(session, owner, repo)
    non_student = {base_owner.lower()} | BOT_LOGINS

    items: list[dict] = []
    for iss in issues:
        num = iss["number"]

        comments = []
        if iss.get("comments", 0):
            comments = populate._get_paginated(
                session, f"{api}/repos/{owner}/{repo}/issues/{num}/comments"
            )
        comment_actors = sorted({
            c["user"]["login"] for c in comments if c.get("user")
        })
        comment_items = [
            {
                "author": (c.get("user") or {}).get("login"),
                "created_at": c.get("created_at"),
                "body": (c.get("body") or "").strip(),
            }
            for c in comments
        ]

        events = populate._get_paginated(
            session, f"{api}/repos/{owner}/{repo}/issues/{num}/events"
        )
        event_types = sorted({e["event"] for e in events})

        closed_by = (iss.get("closed_by") or {}).get("login")
        if not closed_by:
            for e in events:
                if e["event"] == "closed" and e.get("actor"):
                    closed_by = e["actor"]["login"]
                    break

        assignees = [a["login"] for a in iss.get("assignees", [])]
        boxes = _checkboxes(iss.get("body"))
        student_comment_actors = [a for a in comment_actors if a.lower() not in non_student]
        student_events = [
            e for e in events
            if (e.get("actor") or {}).get("login", "").lower() not in non_student
        ]
        interacted = bool(
            iss["state"] == "closed"
            or assignees
            or student_comment_actors
            or boxes["done"]
            or student_events
        )

        items.append({
            "number": num,
            "title": iss["title"],
            "state": iss["state"],
            "created_at": iss["created_at"],
            "closed_at": iss.get("closed_at"),
            "closed_by": closed_by,
            "opened_by": (iss.get("user") or {}).get("login"),
            "assignees": assignees,
            "labels": [l["name"] for l in iss.get("labels", [])],
            "comments_count": iss.get("comments", 0),
            "comment_actors": comment_actors,
            "comments": comment_items,
            "event_types": event_types,
            "checkboxes": boxes,
            "interacted": interacted,
        })

    def _is_student(login: str | None) -> bool:
        return bool(login) and login.lower() not in non_student

    summary = {
        "count": len(items),
        "open": sum(1 for it in items if it["state"] == "open"),
        "closed": sum(1 for it in items if it["state"] == "closed"),
        "closed_by_student": sum(1 for it in items if _is_student(it["closed_by"])),
        "with_comments": sum(1 for it in items if it["comments_count"]),
        "with_assignee": sum(1 for it in items if it["assignees"]),
        "with_labels": sum(
            1 for it in items
            if any(l.lower() != DELIVERABLE_LABEL for l in it["labels"])
        ),
        "interacted": sum(1 for it in items if it["interacted"]),
        "checkboxes_done": sum(it["checkboxes"]["done"] for it in items),
        "checkboxes_total": sum(it["checkboxes"]["total"] for it in items),
        "items": items,
    }

    by_title = {populate._normalize_title(it["title"]): it for it in items}
    assignment: list[dict] = []
    for t in templates:
        it = by_title.get(populate._normalize_title(t.title))
        assignment.append({
            "template_title": t.title,
            "found": it is not None,
            "number": it["number"] if it else None,
            "state": it["state"] if it else None,
            "interacted": bool(it["interacted"]) if it else False,
            "checkboxes": it["checkboxes"] if it else {"done": 0, "total": 0},
        })
    return summary, assignment


def collect_prs(session, owner: str, repo: str) -> dict:
    """PRs, plus per-PR reviews, commits, and changed files - the commits and
    files (not the local git branch) are what individual detection is built
    on, since a merged PR's branch is often deleted afterwards."""
    api = populate.GITHUB_API
    prs = populate._get_paginated(
        session, f"{api}/repos/{owner}/{repo}/pulls", params={"state": "all"}
    )
    items = []
    for pr in prs:
        base_repo = (pr["base"].get("repo") or {}).get("full_name")
        num = pr["number"]
        reviews = populate._get_paginated(session, f"{api}/repos/{owner}/{repo}/pulls/{num}/reviews")
        raw_commits = populate._get_paginated(session, f"{api}/repos/{owner}/{repo}/pulls/{num}/commits")
        raw_files = populate._get_paginated(session, f"{api}/repos/{owner}/{repo}/pulls/{num}/files")

        commits = []
        for c in raw_commits:
            commit = c.get("commit") or {}
            author_info = commit.get("author") or {}
            gh_author = c.get("author") or {}
            commits.append({
                "sha": c.get("sha"),
                "author_name": author_info.get("name"),
                "author_email": (author_info.get("email") or "").lower(),
                "author_login": (gh_author or {}).get("login"),
                "authored_at": author_info.get("date"),
                "message": commit.get("message", ""),
            })

        items.append({
            "number": num,
            "title": pr["title"],
            "state": pr["state"],
            "created_at": pr["created_at"],
            "merged_at": pr.get("merged_at"),
            "head": pr["head"]["ref"],
            "base": pr["base"]["ref"],
            "base_repo": base_repo,
            "to_upstream": bool(base_repo and base_repo.lower() != f"{owner}/{repo}".lower()),
            "user": (pr.get("user") or {}).get("login"),
            "reviews": [
                {
                    "login": (r.get("user") or {}).get("login"),
                    "state": r.get("state"),
                    "submitted_at": r.get("submitted_at"),
                }
                for r in reviews if r.get("user")
            ],
            "commits": commits,
            "files": [
                {"filename": f.get("filename"), "patch": f.get("patch", "")}
                for f in raw_files
            ],
        })
    return {
        "count": len(items),
        "open": sum(1 for p in items if p["state"] == "open"),
        "closed": sum(1 for p in items if p["state"] == "closed"),
        "merged": sum(1 for p in items if p["merged_at"]),
        "to_upstream": sum(1 for p in items if p["to_upstream"]),
        "with_review": sum(1 for p in items if p["reviews"]),
        "items": items,
    }


# --------------------------------------------------------------------------- main

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _write_csv(path: str, rows: list[dict], columns: list[str]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)


def _timestamped(path: str) -> str:
    root, ext = os.path.splitext(path)
    return f"{root}-{dt.datetime.now():%Y%m%d-%H%M%S}{ext}"


def _save_output(path: str, saver, *, label: str) -> tuple[str, bool]:
    """Run ``saver(path)``; if the file is locked (open in Excel), wait and
    retry, then fall back to a timestamped copy.

    Returns (path_written, is_fallback).
    """
    for attempt in range(3):
        try:
            saver(path)
            return path, False
        except (OSError, PermissionError) as exc:
            if attempt < 2:
                print(populate.warn(
                    f"  {label}: {os.path.basename(path)} is locked ({exc}); "
                    f"close it in Excel - retrying in 2s..."
                ))
                time.sleep(2)
            else:
                alt = _timestamped(path)
                print(populate.error(
                    f"  {label}: still locked - wrote {os.path.basename(alt)} instead."
                ))
                saver(alt)
                return alt, True


def summary_row(rec: dict) -> dict:
    """Flatten one fork's TEAM-level data into a single wide row.

    Empty string ("") means "not collected" (that section was skipped or
    errored); a real 0/False means "collected, and the value is empty/no".
    """
    fork = rec["fork"]
    git = rec.get("git")
    issues = rec.get("issues")
    prs = rec.get("pull_requests")
    assignment = rec.get("assignment_issues") or []
    scan = rec.get("scan")
    individuals = rec.get("individuals")

    row: dict = {
        "login": fork["owner"],
        "full_name": fork["full_name"],
        "clone_url": fork["clone_url"],
        "cloned": rec.get("git_action") or "no",
        "readme_present": (
            "" if rec.get("readme_present") is None
            else ("yes" if rec.get("readme_present") else "no")
        ),
        "git_error": rec.get("git_error") or "",
        "issues_error": rec.get("issues_error") or "",
        "scan_error": rec.get("scan_error") or "",
        "individuals_error": rec.get("individuals_error") or "",
    }

    # --- git history -----------------------------------------------------
    if git:
        kinds = git.get("kinds", {})
        authors = git.get("authors", {})
        row.update({
            "total_commits": git.get("total_commits", 0),
            "distinct_authors": git.get("distinct_authors", 0),
            "distinct_author_names": len({
                a["name"].strip().lower() for a in authors.values()
            }),
            "authors": "; ".join(
                f"{a['name']}({a['commits']})"
                for a in sorted(authors.values(), key=lambda x: -x["commits"])
            ),
            "active_days": git.get("active_days", 0),
            "first_commit": (git.get("first_commit") or "")[:10],
            "last_commit": (git.get("last_commit") or "")[:10],
            "merge_commits": git.get("merge_commits", 0),
            "feature_commits": kinds.get("feature", 0),
            "fix_commits": kinds.get("fix", 0),
            "docs_commits": kinds.get("docs", 0),
            "refactor_commits": kinds.get("refactor", 0),
            "test_commits": kinds.get("test", 0),
            "chore_commits": kinds.get("chore", 0),
            "other_commits": kinds.get("other", 0),
            "extra_branches": "; ".join(git.get("extra_branches", [])),
            "insertions": git.get("total_insertions", 0),
            "deletions": git.get("total_deletions", 0),
        })
    else:
        for key in (
            "total_commits", "distinct_authors", "distinct_author_names", "authors",
            "active_days", "first_commit", "last_commit", "merge_commits",
            "feature_commits", "fix_commits", "docs_commits", "refactor_commits",
            "test_commits", "chore_commits", "other_commits", "extra_branches",
            "insertions", "deletions",
        ):
            row[key] = ""

    # --- issue engagement (across ALL issues on the fork) ---------------
    if issues:
        row.update({
            "issues_total": issues.get("count", 0),
            "issues_open": issues.get("open", 0),
            "issues_closed": issues.get("closed", 0),
            "issues_closed_by_student": issues.get("closed_by_student", 0),
            "issues_with_comments": issues.get("with_comments", 0),
            "issues_with_assignee": issues.get("with_assignee", 0),
            "issues_with_labels": issues.get("with_labels", 0),
            "issues_interacted": issues.get("interacted", 0),
            "checkboxes_done": issues.get("checkboxes_done", 0),
            "checkboxes_total": issues.get("checkboxes_total", 0),
        })
    else:
        for key in (
            "issues_total", "issues_open", "issues_closed", "issues_closed_by_student",
            "issues_with_comments", "issues_with_assignee", "issues_with_labels",
            "issues_interacted", "checkboxes_done", "checkboxes_total",
        ):
            row[key] = ""

    # --- assignment issues (matched by title against issues_data.json) --
    if issues is not None:
        row.update({
            "assignment_found": sum(1 for a in assignment if a["found"]),
            "assignment_closed": sum(1 for a in assignment if a["state"] == "closed"),
            "assignment_interacted": sum(1 for a in assignment if a["interacted"]),
            "assignment_checkboxes_done": sum(a["checkboxes"]["done"] for a in assignment),
            "assignment_checkboxes_total": sum(a["checkboxes"]["total"] for a in assignment),
        })
    else:
        for key in (
            "assignment_found", "assignment_closed", "assignment_interacted",
            "assignment_checkboxes_done", "assignment_checkboxes_total",
        ):
            row[key] = ""

    # --- pull requests (+ reviews) ---------------------------------------
    if prs:
        row.update({
            "prs_total": prs.get("count", 0),
            "prs_open": prs.get("open", 0),
            "prs_merged": prs.get("merged", 0),
            "prs_to_upstream": prs.get("to_upstream", 0),
            "prs_with_review": prs.get("with_review", 0),
        })
    else:
        for key in ("prs_total", "prs_open", "prs_merged", "prs_to_upstream", "prs_with_review"):
            row[key] = ""

    # --- integrated Makefile (presence only) -----------------------------
    row["makefile_present"] = "" if not scan else ("yes" if scan.get("makefile_present") else "no")

    # --- individuals roll-up ----------------------------------------------
    if individuals is not None:
        row["individuals_count"] = len(individuals)
        row["direct_to_main_commits_total"] = sum(
            i.get("direct_to_main_commits", 0) for i in individuals
        )
    else:
        row["individuals_count"] = ""
        row["direct_to_main_commits_total"] = ""

    return row


def individual_row(ind: dict, fork_login: str, fork_full_name: str) -> dict:
    """Flatten one individual's record into a single wide row for
    individuals.csv / the Overview-style listing."""
    own_prs = ind.get("own_prs") or []
    tutorial = ind.get("tutorial") or {}
    return {
        "fork_login": fork_login,
        "fork_full_name": fork_full_name,
        "name": ind["name"],
        "identity": ind["key"],
        "branches_created": "; ".join(ind.get("branches_created", [])),
        "branches_updated": "; ".join(ind.get("branches_updated", [])),
        "commits_own_branch": ind.get("commits_own_branch", 0),
        "commits_other_branches": ind.get("commits_other_branches", 0),
        "readme_touched": "yes" if ind.get("readme_touched") else "no",
        "issue_ref_mentioned": "yes" if ind.get("issue_ref_mentioned") else "no",
        "loop_detected": "yes" if tutorial.get("loop") else "no",
        "regex_detected": "yes" if tutorial.get("regex") else "no",
        "interpolation_detected": "yes" if tutorial.get("interpolation") else "no",
        "own_pr_numbers": "; ".join(str(p["number"]) for p in own_prs),
        "own_pr_merged": "; ".join("yes" if p["merged"] else "no" for p in own_prs),
        "reviewed_prs_count": len(ind.get("reviewed_prs", [])),
        "reviewed_prs": "; ".join(str(n) for n in ind.get("reviewed_prs", [])),
        "direct_to_main_commits": ind.get("direct_to_main_commits", 0),
    }


# Column order for summary.csv (also the key order in summary.json rows).
SUMMARY_COLUMNS = [
    "login", "full_name", "clone_url", "cloned", "readme_present",
    "total_commits", "distinct_authors", "distinct_author_names", "authors",
    "active_days", "first_commit", "last_commit", "merge_commits",
    "feature_commits", "fix_commits", "docs_commits", "refactor_commits",
    "test_commits", "chore_commits", "other_commits",
    "extra_branches", "insertions", "deletions",
    "issues_total", "issues_open", "issues_closed", "issues_closed_by_student",
    "issues_with_comments", "issues_with_assignee", "issues_with_labels",
    "issues_interacted", "checkboxes_done", "checkboxes_total",
    "assignment_found", "assignment_closed", "assignment_interacted",
    "assignment_checkboxes_done", "assignment_checkboxes_total",
    "prs_total", "prs_open", "prs_merged", "prs_to_upstream", "prs_with_review",
    "makefile_present", "individuals_count", "direct_to_main_commits_total",
    "git_error", "issues_error", "scan_error", "individuals_error",
]

# Column order for individuals.csv (also the key order in
# summary.json["individuals"] rows).
INDIVIDUAL_COLUMNS = [
    "fork_login", "fork_full_name", "name", "identity",
    "branches_created", "branches_updated",
    "commits_own_branch", "commits_other_branches",
    "readme_touched", "issue_ref_mentioned",
    "loop_detected", "regex_detected", "interpolation_detected",
    "own_pr_numbers", "own_pr_merged",
    "reviewed_prs_count", "reviewed_prs",
    "direct_to_main_commits",
]

# The xlsx-building code (rubric matrix, per-repo sheets, charts) lives in
# build_grading_xlsx.py, which reads summary.json / individuals.json written
# below.


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f"Collect {DELIVERABLE_LABEL} grading data (git history + issues + "
                    f"PR reviews + per-individual signals) from every fork."
    )
    parser.add_argument("--owner", default=populate.DEFAULT_OWNER,
                        help="Owner of the base repository whose forks are graded.")
    parser.add_argument("--repo", default=populate.DEFAULT_REPO,
                        help="Name of the base repository.")
    parser.add_argument("--data-file", default=DEFAULT_DATA_FILE,
                        help="Assignment issue templates (default: sessions/issues/deliverable-3.json).")
    parser.add_argument("--repos-dir", default=DEFAULT_REPOS_DIR,
                        help="Where forks are cloned (default: ../student_repos).")
    parser.add_argument("--out-dir", default=SCRIPT_DIR,
                        help="Where summary.json / summary.csv / individuals.json / "
                             "individuals.csv are written (default: this folder).")
    parser.add_argument("--fork-user", action="append", default=None,
                        help="Restrict to this GitHub login (repeatable).")
    parser.add_argument("--test", action="store_true",
                        help=f"Shortcut for --fork-user {DEFAULT_TEST_FORK_USER} "
                             f"(the test student), unless --fork-user is given.")
    parser.add_argument("--token",
                        default=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"),
                        help="GitHub token (defaults to GITHUB_TOKEN/GH_TOKEN env var).")
    parser.add_argument("--limit", type=int, default=None,
                        help="Only process the first N forks (debugging).")
    parser.add_argument("--skip-clone", action="store_true",
                        help="Do not clone/fetch; use whatever is already in --repos-dir.")
    parser.add_argument("--skip-git", action="store_true",
                        help="Do not read git history (also skips individuals).")
    parser.add_argument("--skip-issues", action="store_true",
                        help="Do not query the issues/PR/review API.")
    parser.add_argument("--skip-scan", action="store_true",
                        help="Do not scan the working tree for the Makefile check.")
    parser.add_argument("--skip-individuals", action="store_true",
                        help="Do not compute per-individual signals (faster, team data only).")
    parser.add_argument("--dry-run", action="store_true",
                        help="List the forks that would be processed, then stop.")
    args = parser.parse_args()

    repos_dir = os.path.abspath(args.repos_dir)
    out_dir = os.path.abspath(args.out_dir)

    if not args.token and not args.skip_issues:
        print(populate.warn(
            "Warning: no GitHub token (set GITHUB_TOKEN or --token). Issue/PR/review data "
            "will likely fail and rate limits are low. Cloning still works."
        ), file=sys.stderr)

    templates = populate.load_issue_templates(args.data_file)
    session = populate.make_session(args.token)

    print(populate.header(f"Grading data collector - {DELIVERABLE_LABEL}"))
    print(populate.dim(f"  base repo:    {args.owner}/{args.repo}"))
    print(populate.dim(f"  templates:    {os.path.basename(args.data_file)} "
                       f"({len(templates)} assignment issue(s))"))
    print(populate.dim(f"  student_repos: {repos_dir}"))

    print(populate.header(f"\nFetching forks of {args.owner}/{args.repo}..."))
    forks = populate.get_forks(session, args.owner, args.repo)

    users = [u.lower() for u in (args.fork_user or [])]
    if args.test and not users:
        users = [DEFAULT_TEST_FORK_USER.lower()]
    if users:
        forks = [f for f in forks if f["owner"]["login"].lower() in users]
    if args.limit:
        forks = forks[:args.limit]

    if not forks:
        print(populate.warn("No matching forks. Nothing to do."))
        return 1

    print(populate.header(f"Processing {len(forks)} fork(s):"))
    for f in forks:
        print(populate.dim(f"  - {f['full_name']}"))
    if args.dry_run:
        print(populate.info("\n[dry-run] stopping before any clone or API call."))
        return 0

    records: list[dict] = []
    for i, fork in enumerate(forks, 1):
        login = fork["owner"]["login"]
        repo = fork["name"]
        default_branch = fork.get("default_branch", "main")
        print(populate.header(f"\n[{i}/{len(forks)}] {fork['full_name']}"))

        rec: dict = {
            "fork": {
                "full_name": fork["full_name"],
                "owner": login,
                "name": repo,
                "html_url": fork["html_url"],
                "clone_url": fork["clone_url"],
                "default_branch": default_branch,
                "created_at": fork.get("created_at"),
                "pushed_at": fork.get("pushed_at"),
                "has_issues": fork.get("has_issues", False),
            },
            "collected_at": _now(),
        }

        dest = os.path.join(repos_dir, login)

        # 1 + 2: clone / fetch and read git history
        if not args.skip_git:
            try:
                if not args.skip_clone:
                    dest, action = clone_or_update(fork, repos_dir)
                    rec["git_action"] = action
                    print(populate.success(f"  {action}: {dest}"))
                elif os.path.isdir(os.path.join(dest, ".git")):
                    rec["git_action"] = "reused"
                    print(populate.dim(f"  reused existing clone: {dest}"))
                else:
                    raise RuntimeError("no existing clone and --skip-clone set")
                rec["git"] = collect_git(dest, default_branch)
                rec["git"]["path"] = dest
                g = rec["git"]
                print(populate.info(
                    f"  git: {g['total_commits']} commit(s), {g['distinct_authors']} author(s), "
                    f"{g['active_days']} active day(s), "
                    f"branches +{len(g['extra_branches'])} "
                    f"[{', '.join(f'{k}:{v}' for k, v in sorted(g['kinds'].items()))}]"
                ))
            except (RuntimeError, OSError) as exc:
                rec["git_error"] = str(exc)
                print(populate.error(f"  git failed: {exc}"))

        # README.md presence + Makefile scan (working tree of whatever clone
        # we have, i.e. the fork's default branch / final merged state)
        if os.path.isdir(os.path.join(dest, ".git")):
            rec["readme_present"] = has_readme(dest)
            if not args.skip_scan:
                try:
                    rec["scan"] = scan_repo(dest)
                    print(populate.info(f"  scan: makefile={rec['scan']['makefile_present']}"))
                except OSError as exc:
                    rec["scan_error"] = str(exc)
                    print(populate.error(f"  scan failed: {exc}"))

        # 3: issue + PR + review data
        if not args.skip_issues:
            if not fork.get("has_issues", False):
                rec["issues_error"] = "issues disabled on fork"
                print(populate.warn("  issues disabled on this fork."))
            else:
                try:
                    rec["issues"], rec["assignment_issues"] = collect_issues(
                        session, login, repo, templates, args.owner
                    )
                    rec["pull_requests"] = collect_prs(session, login, repo)
                    s, a, p = rec["issues"], rec["assignment_issues"], rec["pull_requests"]
                    print(populate.info(
                        f"  issues: {s['count']} total ({s['open']} open / {s['closed']} closed, "
                        f"{s['closed_by_student']} by student), {s['interacted']} interacted, "
                        f"checkboxes {s['checkboxes_done']}/{s['checkboxes_total']} | "
                        f"assignment: {sum(x['found'] for x in a)}/{len(a)} present, "
                        f"{sum(x['interacted'] for x in a)} touched | "
                        f"PRs: {p['count']} ({p['merged']} merged, {p['with_review']} reviewed)"
                    ))
                except Exception as exc:  # noqa: BLE001 - keep going to next fork
                    rec["issues_error"] = str(exc)
                    print(populate.error(f"  issues failed: {exc}"))

        # 4: per-individual signals (needs git history + PR data above)
        if not args.skip_individuals and rec.get("git") and not rec.get("git_error"):
            try:
                pr_items = (rec.get("pull_requests") or {}).get("items", [])
                rec["individuals"] = collect_individuals(dest, default_branch, pr_items)
                n = len(rec["individuals"])
                direct = sum(i["direct_to_main_commits"] for i in rec["individuals"])
                print(populate.info(
                    f"  individuals: {n} found"
                    + (f", {direct} possible direct-to-main commit(s)" if direct else "")
                ))
            except (RuntimeError, OSError) as exc:
                rec["individuals_error"] = str(exc)
                print(populate.error(f"  individuals failed: {exc}"))

        # per-fork json
        try:
            os.makedirs(dest, exist_ok=True)
            with open(os.path.join(dest, "grading_data.json"), "w", encoding="utf-8") as fh:
                json.dump(rec, fh, indent=2, ensure_ascii=False)
        except OSError as exc:
            print(populate.warn(f"  could not write grading_data.json: {exc}"))

        records.append(rec)

    # combined outputs
    os.makedirs(out_dir, exist_ok=True)

    rows = [{col: summary_row(r).get(col, "") for col in SUMMARY_COLUMNS} for r in records]
    individual_rows = [
        {col: individual_row(ind, r["fork"]["owner"], r["fork"]["full_name"]).get(col, "")
         for col in INDIVIDUAL_COLUMNS}
        for r in records
        for ind in (r.get("individuals") or [])
    ]

    payload = {
        "collected_at": _now(),
        "base_repo": f"{args.owner}/{args.repo}",
        "columns": SUMMARY_COLUMNS,
        "individual_columns": INDIVIDUAL_COLUMNS,
        "summary": rows,
        "individuals": individual_rows,
        "forks": records,
    }

    written: list[tuple[str, bool]] = []
    written.append(_save_output(
        os.path.join(out_dir, "summary.json"),
        lambda p: _write_json(p, payload), label="summary.json",
    ))
    written.append(_save_output(
        os.path.join(out_dir, "summary.csv"),
        lambda p: _write_csv(p, rows, SUMMARY_COLUMNS), label="summary.csv",
    ))
    written.append(_save_output(
        os.path.join(out_dir, "individuals.csv"),
        lambda p: _write_csv(p, individual_rows, INDIVIDUAL_COLUMNS), label="individuals.csv",
    ))

    print(populate.header("\nOutputs:"))
    for p, fallback in written:
        line = f"  {p}"
        print(populate.warn(line + "   (fallback name - original was locked)")
              if fallback else populate.header(line))

    if any(fallback for _, fallback in written):
        print(populate.error(
            "\n  One or more files were open (locked by Excel) and were written under a\n"
            "  timestamped name instead. Close them and re-run to refresh the canonical\n"
            "  files."
        ))

    print(populate.success(
        f"Done - {len(records)} fork(s), {len(individual_rows)} individual(s) processed."
    ))
    print(populate.dim("Run build_grading_xlsx.py next to generate the grading workbook."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
