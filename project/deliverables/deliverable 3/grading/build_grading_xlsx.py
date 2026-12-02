#!/usr/bin/env python3
"""Deliverable 3 grading workbook builder.

Reads ``summary.json`` (written by ``collect_grading_data.py``) and writes
``dprep-deliverable-3-grading.xlsx``. Week 4 mixes individual work (10%)
and team work (15%), so the "Grading rubric" sheet uses **one column per
individual**, grouped by fork:

- The 3 individual criteria (Project management / Coding / Versioning) get
  their own cell per student.
- The 2 team criteria (Project management / Automation) are graded once per
  fork and shown as a single **merged cell spanning that fork's students**,
  since every teammate shares the same team-level grade.
- Each student's Overall score (/100) sums their own 3 scores with their
  fork's 2 (shared) team scores.

This script never touches GitHub or git - it only reads the JSON that
``collect_grading_data.py`` already collected.

Usage (from this folder):

    python collect_grading_data.py       # collect first
    python build_grading_xlsx.py         # then build the workbook
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SUMMARY_FILE = os.path.join(SCRIPT_DIR, "summary.json")
XLSX_NAME = "dprep-deliverable-3-grading.xlsx"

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
_REPO_METRICS = [c for c in SUMMARY_COLUMNS if c not in ("login", "full_name", "clone_url")]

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

_XL_BAD_CHARS = re.compile(r"[:\\/?*\[\]]")


def _sheet_name(login: str, used: set[str]) -> str:
    """A valid, unique (<=31 char) Excel sheet name for a fork."""
    name = _XL_BAD_CHARS.sub("_", login).strip() or "repo"
    name = name[:31]
    base, i = name, 2
    while name.lower() in {u.lower() for u in used}:
        suffix = f"_{i}"
        name = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(name)
    return name


def _cell_value(v):
    """Coerce a Python value into something Excel can store in one cell."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (list, tuple)):
        return "; ".join(str(x) for x in v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    return v


def _nsa(part, total, zero="None"):
    if not total:
        return "n/a"
    if not part:
        return zero
    return "All" if part >= total else "Some"


# ------------------------------------------------------------- deduplication

# The collector can end up with more than one identity for the same person
# within a fork: several unlinked git emails all displaying the same name
# (e.g. "Judith van Hemert" from a personal + a university email), and/or a
# bare GitHub login that's clearly derived from a name already seen (e.g.
# "jmvanhemert" for "Judith van Hemert"). This merges those cases from the
# already-collected data - no re-scraping needed. It's deliberately
# conservative: a login only absorbs a name-group when exactly one login
# candidate matches, so two genuinely different people are never combined
# on a coin-flip guess.
_SURNAME_PARTICLES = {"van", "der", "den", "de", "von", "af", "al", "bin", "el", "la", "le", "du"}


def _name_key_parts(name: str) -> tuple[str, str] | None:
    """(first_initial, compact_surname) for a "First [particles] Last"
    display name, or None if it looks like a bare login/handle instead (no
    GitHub username can contain a space, so that's a reliable split)."""
    tokens = [t for t in name.strip().split() if t]
    if len(tokens) < 2:
        return None
    first_initial = tokens[0][0].lower()
    i = len(tokens) - 1
    while i > 0 and tokens[i - 1].lower() in _SURNAME_PARTICLES:
        i -= 1
    surname = "".join(t.lower() for t in tokens[i:])
    return first_initial, surname


def _combine_individuals(group: list[dict]) -> dict:
    """Merge several identity records believed to be the same person into
    one - preferring a login-keyed record's identity/name as the canonical
    one when present."""
    login_rec = next((i for i in group if i["key"].startswith("login:")), None)
    merged = {
        "key": (login_rec or group[0])["key"],
        "name": (login_rec or group[0])["name"],
        "branches_created": [], "branches_updated": [],
        "commits_own_branch": 0, "commits_other_branches": 0,
        "readme_touched": False, "issue_ref_mentioned": False,
        "own_prs": [], "reviewed_prs": [],
        "direct_to_main_commits": 0,
        "tutorial": {"loop": False, "regex": False, "interpolation": False},
    }
    seen_prs: set[int] = set()
    seen_reviewed: set[int] = set()
    for ind in group:
        for b in ind.get("branches_created", []):
            if b not in merged["branches_created"]:
                merged["branches_created"].append(b)
        for b in ind.get("branches_updated", []):
            if b not in merged["branches_updated"]:
                merged["branches_updated"].append(b)
        merged["commits_own_branch"] += ind.get("commits_own_branch", 0)
        merged["commits_other_branches"] += ind.get("commits_other_branches", 0)
        merged["readme_touched"] = merged["readme_touched"] or ind.get("readme_touched", False)
        merged["issue_ref_mentioned"] = merged["issue_ref_mentioned"] or ind.get("issue_ref_mentioned", False)
        merged["direct_to_main_commits"] += ind.get("direct_to_main_commits", 0)
        t = ind.get("tutorial") or {}
        for k in ("loop", "regex", "interpolation"):
            merged["tutorial"][k] = merged["tutorial"][k] or t.get(k, False)
        for pr in ind.get("own_prs", []):
            if pr["number"] not in seen_prs:
                seen_prs.add(pr["number"])
                merged["own_prs"].append(pr)
        for n in ind.get("reviewed_prs", []):
            if n not in seen_reviewed:
                seen_reviewed.add(n)
                merged["reviewed_prs"].append(n)
    return merged


def _dedupe_individuals(individuals: list[dict]) -> list[dict]:
    """Merge probable-duplicate identities within one fork (see module note
    above): identical display names, and a login that looks derived from a
    name group already present."""
    name_groups: dict[tuple[str, str], list[dict]] = {}
    login_shaped: list[dict] = []
    for ind in individuals:
        parts = _name_key_parts(ind["name"])
        if parts:
            name_groups.setdefault(parts, []).append(ind)
        else:
            login_shaped.append(ind)

    # Two different identity keys can still show the exact same login as
    # their display name (e.g. one keyed by that GitHub login, another by a
    # raw email whose git author name was set to the same login string) -
    # merge those unconditionally, it's the same string either way.
    login_name_groups: dict[str, list[dict]] = {}
    for ind in login_shaped:
        login_name_groups.setdefault(ind["name"].lower(), []).append(ind)
    login_shaped = [
        _combine_individuals(group) if len(group) > 1 else group[0]
        for group in login_name_groups.values()
    ]

    used_logins: set[int] = set()
    result: list[dict] = []
    for (initial, surname), group in name_groups.items():
        candidates = [
            i for i, li in enumerate(login_shaped)
            if i not in used_logins
            and li["name"].lower().startswith(initial)
            and li["name"].lower().endswith(surname)
        ]
        if len(candidates) == 1:
            idx = candidates[0]
            used_logins.add(idx)
            result.append(_combine_individuals(group + [login_shaped[idx]]))
        else:
            result.append(_combine_individuals(group) if len(group) > 1 else group[0])

    result.extend(li for i, li in enumerate(login_shaped) if i not in used_logins)
    return sorted(result, key=lambda i: i["name"].lower())


def _flatten_individual(ind: dict, fork_login: str, fork_full_name: str) -> dict:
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


# ------------------------------------------------------------------- rubric

# Individual criteria - one column per student. Each item is an
# auto-detected reference signal (overridable dropdown), not the score
# itself; the score row below is graded manually against the week 4
# rubric's own wording.
_INDIVIDUAL_SECTIONS = [
    ("Project management (individual)", [
        "Is assigned to colleague's PR",
        "Own PR present",
        "Created a meaningful summary",
    ]),
    ("Coding (individual)", [
        "Added meaningful code",
    ]),
    ("Versioning (individual)", [
        "Updated a teammate's branch",
        "Issue reference mentioned",
    ]),
]

# Team criteria - graded once per fork; shown as a single cell merged
# across that fork's student columns.
_TEAM_SECTIONS = [
    ("Project management (team)", [
        "PRs merged",
        "Issues closed",
    ]),
    ("Automation (team)", [
        "Makefile present",
    ]),
]

_DEFAULT_SCALE = ["n/a", "No", "Yes"]
_NSA_SCALE = ["n/a", "None", "Some", "All"]
_LIKERT_SCALE = ["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"]

# Items graded on the agree/disagree Likert scale instead of the default
# n/a/No/Yes - these are quality judgements, so they're left for a human to
# fill in (no auto-detected default value).
_ITEM_SCALES = {
    "Created a meaningful summary": _LIKERT_SCALE,
    "Added meaningful code": _LIKERT_SCALE,
}

_LEVELS = ["Fail", "Sufficient", "Good", "Very good"]
_LEVEL_POINTS = {"Fail": 5, "Sufficient": 10, "Good": 15, "Very good": 20}
_LEVEL_NOTE = "Fail=5, Sufficient=10, Good=15, Very good=20 points (each criterion is worth 20 pts)"


def _level_points_formula(cellref: str) -> str:
    expr = '""'
    for level in reversed(_LEVELS):  # innermost-first: Very good, Good, Sufficient, Fail
        expr = f'IF({cellref}="{level}",{_LEVEL_POINTS[level]},{expr})'
    return expr


def _individual_auto_values(ind: dict) -> dict:
    own_prs = ind.get("own_prs") or []
    return {
        "Is assigned to colleague's PR": "Yes" if ind.get("reviewed_prs") else "No",
        "Own PR present": "Yes" if own_prs else "No",
        # Quality judgements - left blank for a human to grade.
        "Created a meaningful summary": "",
        "Added meaningful code": "",
        "Updated a teammate's branch": "Yes" if ind.get("branches_updated") else "No",
        "Issue reference mentioned": "Yes" if ind.get("issue_ref_mentioned") else "No",
    }


def _team_auto_values(rec: dict) -> dict:
    prs = rec.get("pull_requests") or {}
    issues = rec.get("issues") or {}
    scan = rec.get("scan") or {}
    return {
        "PRs merged": _nsa(prs.get("merged", 0), prs.get("count", 0)),
        "Issues closed": _nsa(issues.get("closed", 0), issues.get("count", 0)),
        "Makefile present": "n/a" if not scan else ("Yes" if scan.get("makefile_present") else "No"),
    }


# Distinct, light background tints so each fork's block of student columns
# is visually easy to tell apart at a glance. Applied as a plain cell fill
# under the item/score conditional formatting (which still overrides it on
# a graded cell), so it shows through on headers, notes, and blank cells.
_FORK_TINTS = [
    "FDE2E2", "E2F0FD", "E2FDE6", "FDF6E2", "F0E2FD", "FDE2F6",
    "E2FDF6", "FDEAE2", "E2E8FD", "F6FDE2", "FCE2FD", "E2FDCB",
]


def rubric_matrix(ws, start_row, records, bold, title_font, head_fill, wrap_top,
                   item_fills, level_fills, CellIsRule, ColorScaleRule, DataValidation,
                   get_column_letter, PatternFill):
    # Only forks with at least one individual get a column group - a fork
    # with none has nothing to hang the (per-student) rubric columns off of.
    groups = [(rec, rec.get("individuals") or []) for rec in records]
    groups = [(rec, inds) for rec, inds in groups if inds]

    col = 3  # column A = item label, B = scale
    fork_ranges: list[tuple[dict, int, int]] = []  # (rec, first_col, last_col)
    headers: list[str] = []
    all_individuals: list[tuple[dict, dict]] = []  # (rec, individual)
    for rec, inds in groups:
        first = col
        for ind in inds:
            headers.append(f"{ind['name']} ({rec['fork']['owner']})")
            all_individuals.append((rec, ind))
            col += 1
        fork_ranges.append((rec, first, col - 1))
    n = len(headers)
    last_col_idx = max(col - 1, 3)
    first_col = get_column_letter(3)
    last_col = get_column_letter(last_col_idx)

    r = start_row

    def _paint(first_row, last_row, fills):
        if not n:
            return
        rng = f"{first_col}{first_row}:{last_col}{last_row}"
        for value, fill in fills:
            ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{value}"'], fill=fill))

    def _header_row():
        nonlocal r
        for ci, h in enumerate(["item", "scale", *headers], 1):
            cell = ws.cell(row=r, column=ci, value=h)
            cell.font = bold
            cell.fill = head_fill
        r += 1

    individual_score_rows: list[int] = []
    for section_name, items in _INDIVIDUAL_SECTIONS:
        ws.cell(row=r, column=1, value=section_name).font = title_font
        r += 1
        _header_row()
        item_first = r
        for item_label in items:
            options = _ITEM_SCALES.get(item_label, _DEFAULT_SCALE)
            ws.cell(row=r, column=1, value=item_label).alignment = wrap_top
            ws.cell(row=r, column=2, value=" / ".join(options)).alignment = wrap_top
            dv = DataValidation(type="list", formula1='"%s"' % ",".join(options), allow_blank=True)
            ws.add_data_validation(dv)
            for j, (rec, ind) in enumerate(all_individuals):
                values = _individual_auto_values(ind)
                cell = ws.cell(row=r, column=3 + j, value=values.get(item_label, ""))
                cell.alignment = wrap_top
                dv.add(cell)
            r += 1
        _paint(item_first, r - 1, item_fills)
        r += 1  # blank row before notes

        ws.cell(row=r, column=1, value="Notes").font = bold
        for j in range(n):
            ws.cell(row=r, column=3 + j).alignment = wrap_top
        r += 1

        ws.cell(row=r, column=1, value=f"{section_name} score (/20)").font = bold
        ws.cell(row=r, column=2, value=" / ".join(_LEVELS)).alignment = wrap_top
        dv = DataValidation(type="list", formula1='"%s"' % ",".join(_LEVELS), allow_blank=True)
        ws.add_data_validation(dv)
        for j in range(n):
            cell = ws.cell(row=r, column=3 + j)
            cell.alignment = wrap_top
            dv.add(cell)
        _paint(r, r, level_fills)
        individual_score_rows.append(r)
        r += 1
        r += 1  # blank row before next section

    team_score_rows: list[int] = []
    for section_name, items in _TEAM_SECTIONS:
        ws.cell(row=r, column=1, value=section_name).font = title_font
        r += 1
        _header_row()
        item_first = r
        for item_label in items:
            options = _NSA_SCALE if item_label in ("PRs merged", "Issues closed") else _DEFAULT_SCALE
            ws.cell(row=r, column=1, value=item_label).alignment = wrap_top
            ws.cell(row=r, column=2, value=" / ".join(options)).alignment = wrap_top
            dv = DataValidation(type="list", formula1='"%s"' % ",".join(options), allow_blank=True)
            ws.add_data_validation(dv)
            for rec, first, last in fork_ranges:
                value = _team_auto_values(rec).get(item_label, "")
                if last > first:
                    ws.merge_cells(start_row=r, start_column=first, end_row=r, end_column=last)
                cell = ws.cell(row=r, column=first, value=value)
                cell.alignment = wrap_top
                dv.add(cell)
            r += 1
        _paint(item_first, r - 1, item_fills)
        r += 1  # blank row before notes

        ws.cell(row=r, column=1, value="Notes").font = bold
        for rec, first, last in fork_ranges:
            if last > first:
                ws.merge_cells(start_row=r, start_column=first, end_row=r, end_column=last)
            ws.cell(row=r, column=first).alignment = wrap_top
        r += 1

        ws.cell(row=r, column=1, value=f"{section_name} score (/20)").font = bold
        ws.cell(row=r, column=2, value=" / ".join(_LEVELS)).alignment = wrap_top
        dv = DataValidation(type="list", formula1='"%s"' % ",".join(_LEVELS), allow_blank=True)
        ws.add_data_validation(dv)
        for rec, first, last in fork_ranges:
            if last > first:
                ws.merge_cells(start_row=r, start_column=first, end_row=r, end_column=last)
            cell = ws.cell(row=r, column=first)
            cell.alignment = wrap_top
            dv.add(cell)
        _paint(r, r, level_fills)
        team_score_rows.append(r)
        r += 1
        r += 1  # blank row before next section

    # Overall: each student's own 3 individual scores + their fork's 2
    # (shared, merged) team scores - read from the fork's anchor column.
    ws.cell(row=r, column=1, value="Overall score (/100)").font = title_font
    ws.cell(row=r, column=2, value=_LEVEL_NOTE).alignment = wrap_top
    anchor_col_of: dict[int, int] = {}
    for _rec, first, last in fork_ranges:
        for c in range(first, last + 1):
            anchor_col_of[c] = first
    for j in range(n):
        col_idx = 3 + j
        col_letter = get_column_letter(col_idx)
        anchor_letter = get_column_letter(anchor_col_of.get(col_idx, col_idx))
        terms = [_level_points_formula(f"{col_letter}{row}") for row in individual_score_rows]
        terms += [_level_points_formula(f"{anchor_letter}{row}") for row in team_score_rows]
        sum_expr = "+".join(f'IF({t}="",0,{t})' for t in terms)
        any_graded = "+".join(f'--({col_letter}{row}<>"")' for row in individual_score_rows)
        any_graded += "+" + "+".join(f'--({anchor_letter}{row}<>"")' for row in team_score_rows)
        c = ws.cell(row=r, column=col_idx, value=f'=IF(({any_graded})=0,"n/a",{sum_expr})')
        c.number_format = "0"
        c.font = bold
    ws.conditional_formatting.add(
        f"{first_col}{r}:{last_col}{r}",
        ColorScaleRule(start_type="num", start_value=0, start_color="F8696B",
                        mid_type="num", mid_value=50, mid_color="FFEB84",
                        end_type="num", end_value=100, end_color="63BE7B"),
    )
    r += 1

    # One distinct background tint per fork, applied across every row of the
    # matrix (headers, items, notes, scores) so its block of columns is easy
    # to tell apart at a glance - the item/score conditional formatting above
    # still overrides this on any cell where it actually matches a value.
    for idx, (_rec, first, last) in enumerate(fork_ranges):
        fill = PatternFill("solid", fgColor=_FORK_TINTS[idx % len(_FORK_TINTS)])
        for row in range(start_row, r):
            for col in range(first, last + 1):
                ws.cell(row=row, column=col).fill = fill

    return r


# --------------------------------------------------------------------- xlsx

def write_xlsx(path: str, records: list[dict], rows: list[dict], individual_rows: list[dict],
               base_repo: str, collected_at: str) -> None:
    from openpyxl import Workbook
    from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.chart import BarChart, PieChart, Reference

    bold = Font(bold=True)
    title_font = Font(bold=True, size=12, color="1F4E78")
    head_fill = PatternFill("solid", fgColor="DDEBF7")
    wrap_top = Alignment(vertical="top", wrap_text=True)

    rubric_fills = {
        "good": PatternFill("solid", fgColor="C6EFCE"),
        "okgood": PatternFill("solid", fgColor="E2EFDA"),
        "some": PatternFill("solid", fgColor="FFEB9C"),
        "warn": PatternFill("solid", fgColor="FCE4D6"),
        "bad": PatternFill("solid", fgColor="FFC7CE"),
        "na": PatternFill("solid", fgColor="D9D9D9"),
    }
    item_fills = [
        ("All", rubric_fills["good"]),
        ("Yes", rubric_fills["good"]),
        ("Strongly agree", rubric_fills["good"]),
        ("Some", rubric_fills["some"]),
        ("Agree", rubric_fills["okgood"]),
        ("Neutral", rubric_fills["some"]),
        ("Disagree", rubric_fills["warn"]),
        ("No", rubric_fills["bad"]),
        ("None", rubric_fills["bad"]),
        ("Strongly disagree", rubric_fills["bad"]),
        ("n/a", rubric_fills["na"]),
    ]
    level_fills = [
        ("Very good", rubric_fills["good"]),
        ("Good", rubric_fills["okgood"]),
        ("Sufficient", rubric_fills["some"]),
        ("Fail", rubric_fills["bad"]),
    ]

    def autosize(ws, max_width=80):
        for col in ws.columns:
            letter = get_column_letter(col[0].column)
            longest = max((len(str(c.value)) for c in col if c.value is not None), default=0)
            ws.column_dimensions[letter].width = min(max(longest + 2, 10), max_width)

    def table(ws, start_row, title, headers, data_rows):
        r = start_row
        if title:
            c = ws.cell(row=r, column=1, value=title)
            c.font = title_font
            r += 1
        for ci, h in enumerate(headers, 1):
            c = ws.cell(row=r, column=ci, value=h)
            c.font = bold
            c.fill = head_fill
        r += 1
        for dr in data_rows:
            for ci, v in enumerate(dr, 1):
                ws.cell(row=r, column=ci, value=_cell_value(v)).alignment = wrap_top
            r += 1
        return r + 1

    def repo_charts(ws, start_row, git):
        commits = git.get("commits") or []
        authors_map = git.get("authors") or {}
        if not commits or not authors_map:
            return start_row

        ordered = sorted(authors_map.items(), key=lambda kv: -kv[1]["commits"])
        names = [a["name"] for _, a in ordered]
        col_of = {e: i for i, (e, _) in enumerate(ordered)}

        per_day: dict[str, list[int]] = {}
        for c in commits:
            day = (c.get("authored_at") or "")[:10]
            i = col_of.get(c["author_email"])
            if not day or i is None:
                continue
            per_day.setdefault(day, [0] * len(names))[i] += 1
        days = sorted(per_day)

        anchor_col = get_column_letter(max(16, len(names) + 3))
        r = start_row
        ws.cell(row=r, column=1, value="Charts").font = title_font
        r += 1

        hdr = r
        ws.cell(row=hdr, column=1, value="commits/day").font = bold
        for j, nm in enumerate(names):
            cell = ws.cell(row=hdr, column=2 + j, value=nm)
            cell.font = bold
            cell.fill = head_fill
        r += 1
        first = r
        for day in days:
            ws.cell(row=r, column=1, value=day)
            for j, v in enumerate(per_day[day]):
                ws.cell(row=r, column=2 + j, value=v)
            r += 1
        last = r - 1

        if days:
            bar = BarChart()
            bar.type = "col"
            bar.grouping = "stacked"
            bar.overlap = 100
            bar.title = "Commit history - commits per day, stacked by author"
            bar.y_axis.title = "commits"
            bar.add_data(
                Reference(ws, min_col=2, max_col=1 + len(names), min_row=hdr, max_row=last),
                titles_from_data=True,
            )
            bar.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
            bar.height, bar.width = 8, 24
            ws.add_chart(bar, f"{anchor_col}{start_row}")

        r += 1
        top = r
        ws.cell(row=top, column=1, value="author").font = bold
        ws.cell(row=top, column=2, value="commits").font = bold
        r += 1
        body = r
        for _, a in ordered:
            ws.cell(row=r, column=1, value=a["name"])
            ws.cell(row=r, column=2, value=a["commits"])
            r += 1
        pie = PieChart()
        pie.title = "Commits per author"
        pie.add_data(Reference(ws, min_col=2, min_row=top, max_row=r - 1), titles_from_data=True)
        pie.set_categories(Reference(ws, min_col=1, min_row=body, max_row=r - 1))
        pie.height, pie.width = 8, 12
        ws.add_chart(pie, f"{anchor_col}{start_row + 18}")
        r += 1
        return r

    wb = Workbook()

    # ---------------------------------------------------------------- Overview
    ov = wb.active
    ov.title = "Overview"
    ov.cell(row=1, column=1, value=f"Deliverable 3 grading overview - {base_repo}").font = title_font
    ov.cell(row=2, column=1, value=f"collected {collected_at}  |  {len(rows)} fork(s)")
    header_row = 4
    for ci, col in enumerate(SUMMARY_COLUMNS, 1):
        c = ov.cell(row=header_row, column=ci, value=col)
        c.font = bold
        c.fill = head_fill
    for ri, row in enumerate(rows, header_row + 1):
        for ci, col in enumerate(SUMMARY_COLUMNS, 1):
            ov.cell(row=ri, column=ci, value=_cell_value(row.get(col, "")))
    last_col = get_column_letter(len(SUMMARY_COLUMNS))
    ov.auto_filter.ref = f"A{header_row}:{last_col}{header_row + len(rows)}"
    ov.freeze_panes = f"C{header_row + 1}"
    autosize(ov, max_width=45)

    # -------------------------------------------------------------- Individuals
    iv = wb.create_sheet("Individuals")
    iv.cell(row=1, column=1, value=f"Individuals overview - {base_repo}").font = title_font
    iv.cell(row=2, column=1, value=f"collected {collected_at}  |  {len(individual_rows)} individual(s)")
    header_row = 4
    for ci, col in enumerate(INDIVIDUAL_COLUMNS, 1):
        c = iv.cell(row=header_row, column=ci, value=col)
        c.font = bold
        c.fill = head_fill
    for ri, row in enumerate(individual_rows, header_row + 1):
        for ci, col in enumerate(INDIVIDUAL_COLUMNS, 1):
            iv.cell(row=ri, column=ci, value=_cell_value(row.get(col, "")))
    last_col = get_column_letter(len(INDIVIDUAL_COLUMNS))
    iv.auto_filter.ref = f"A{header_row}:{last_col}{header_row + len(individual_rows)}"
    iv.freeze_panes = f"C{header_row + 1}"
    autosize(iv, max_width=40)

    # ----------------------------------------------------- Grading rubric sheet
    rb = wb.create_sheet("Grading rubric")
    rb.cell(row=1, column=1, value=f"Grading rubric (week 4) - {base_repo}").font = title_font
    rb.cell(row=2, column=1, value=f"collected {collected_at}  |  {len(rows)} fork(s)")
    rubric_matrix(rb, 4, records, bold, title_font, head_fill, wrap_top, item_fills, level_fills,
                  CellIsRule, ColorScaleRule, DataValidation, get_column_letter, PatternFill)
    autosize(rb, max_width=40)

    # --------------------------------------------------------- per-repo sheets
    used = {"Overview", "Individuals", "Grading rubric"}
    for rec, row in zip(records, rows):
        fork = rec["fork"]
        ws = wb.create_sheet(_sheet_name(fork["owner"], used))
        git = rec.get("git") or {}
        issues = rec.get("issues") or {}
        prs = rec.get("pull_requests") or {}
        assignment = rec.get("assignment_issues") or []
        individuals = rec.get("individuals") or []

        ws.cell(row=1, column=1, value=fork["full_name"]).font = title_font
        r = table(ws, 3, "Repository", ["field", "value"], [
            ("html_url", fork.get("html_url")),
        ])

        if individuals:
            r = table(
                ws, r, f"Individuals ({len(individuals)})",
                ["name", "branches_created", "branches_updated", "commits_own_branch",
                 "commits_other_branches", "readme_touched", "issue_ref_mentioned",
                 "own_prs", "reviewed_prs", "direct_to_main_commits"],
                [
                    (i["name"], i["branches_created"], i["branches_updated"],
                     i["commits_own_branch"], i["commits_other_branches"], i["readme_touched"],
                     i["issue_ref_mentioned"],
                     [p["number"] for p in i.get("own_prs", [])], i.get("reviewed_prs", []),
                     i["direct_to_main_commits"])
                    for i in individuals
                ],
            )

        if git.get("authors"):
            r = table(ws, r, "Authors", ["name", "email", "commits", "lines +", "lines -"], [
                (a["name"], email, a["commits"], a.get("insertions", 0), a.get("deletions", 0))
                for email, a in sorted(git["authors"].items(), key=lambda kv: -kv[1]["commits"])
            ])

        if git.get("branches"):
            extra = set(git.get("extra_branches", []))
            r = table(ws, r, "Branches", ["branch", "beyond main/default"],
                      [(b, "yes" if b.split("/")[-1] in extra else "") for b in git["branches"]])

        if git.get("commits"):
            r = table(
                ws, r, f"Commits ({len(git['commits'])})",
                ["authored", "author", "email", "kind", "merge",
                 "files", "insertions", "deletions", "subject", "refs"],
                [
                    (c["authored_at"][:16].replace("T", " "), c["author_name"], c["author_email"],
                     c["kind"], c["is_merge"], c["files_changed"], c["insertions"],
                     c["deletions"], c["subject"], c["refs"])
                    for c in git["commits"]
                ],
            )

        if issues.get("items"):
            r = table(
                ws, r, f"Issues ({issues.get('count', 0)})",
                ["#", "title", "state", "opened_by", "closed_by", "closed_at",
                 "assignees", "labels", "comments", "comment_actors",
                 "cb_done", "cb_total", "events", "interacted"],
                [
                    (it["number"], it["title"], it["state"], it["opened_by"], it["closed_by"],
                     it["closed_at"], it["assignees"], it["labels"], it["comments_count"],
                     it["comment_actors"], it["checkboxes"]["done"], it["checkboxes"]["total"],
                     it["event_types"], it["interacted"])
                    for it in issues["items"]
                ],
            )

        if assignment:
            r = table(
                ws, r, "Assignment issues (matched from issues_data.json)",
                ["template_title", "found", "#", "state", "interacted", "cb_done", "cb_total"],
                [
                    (a["template_title"], a["found"], a["number"], a["state"],
                     a["interacted"], a["checkboxes"]["done"], a["checkboxes"]["total"])
                    for a in assignment
                ],
            )

        if prs.get("items"):
            r = table(
                ws, r, f"Pull requests ({prs.get('count', 0)})",
                ["#", "title", "state", "head", "user", "reviewers",
                 "created_at", "merged_at"],
                [
                    (p["number"], p["title"], p["state"], p["head"], p["user"],
                     [rv["login"] for rv in p.get("reviews", [])],
                     p["created_at"], p["merged_at"])
                    for p in prs["items"]
                ],
            )

        r = table(ws, r, "Key metrics", ["metric", "value"],
                  [(m, row.get(m, "")) for m in _REPO_METRICS])

        repo_charts(ws, r, git)

        autosize(ws, max_width=70)

    wb.save(path)


def _timestamped(path: str) -> str:
    root, ext = os.path.splitext(path)
    return f"{root}-{dt.datetime.now():%Y%m%d-%H%M%S}{ext}"


def _save_with_retry(path: str, saver, label: str) -> tuple[str, bool]:
    for attempt in range(3):
        try:
            saver(path)
            return path, False
        except (OSError, PermissionError) as exc:
            if attempt < 2:
                print(f"  {label}: locked ({exc}); close it in Excel - retrying in 2s...")
                time.sleep(2)
            else:
                alt = _timestamped(path)
                print(f"  {label}: still locked - wrote {os.path.basename(alt)} instead.")
                saver(alt)
                return alt, True


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the deliverable 3 grading workbook.")
    parser.add_argument("--summary-file", default=DEFAULT_SUMMARY_FILE,
                        help="summary.json written by collect_grading_data.py.")
    parser.add_argument("--out-dir", default=SCRIPT_DIR)
    args = parser.parse_args()

    if not os.path.isfile(args.summary_file):
        print(f"error: {args.summary_file} not found - run collect_grading_data.py first.",
              file=sys.stderr)
        return 1

    with open(args.summary_file, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    records = payload.get("forks", [])
    rows = payload.get("summary", [])
    if not records:
        print("No forks in summary.json - nothing to build.", file=sys.stderr)
        return 1

    for rec in records:
        rec["individuals"] = _dedupe_individuals(rec.get("individuals") or [])
    individual_rows = [
        _flatten_individual(ind, rec["fork"]["owner"], rec["fork"]["full_name"])
        for rec in records
        for ind in rec["individuals"]
    ]

    try:
        import openpyxl  # noqa: F401
    except ImportError:
        print("openpyxl not installed - run: pip install openpyxl", file=sys.stderr)
        return 1

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    path, fallback = _save_with_retry(
        os.path.join(out_dir, XLSX_NAME),
        lambda p: write_xlsx(p, records, rows, individual_rows,
                              payload.get("base_repo", ""), payload.get("collected_at", "")),
        XLSX_NAME,
    )
    print(f"Wrote {path}")
    if fallback:
        print(f"  (original {XLSX_NAME} was locked - close it in Excel and re-run to refresh it.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
