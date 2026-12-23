#!/usr/bin/env python3
"""Conductor task_design.md: present, filled in, laid out as the template lays it out,
and consistent with the workstream it comes from.

Follows Conductor's task_design.md template (td-template-0.4; a copy is
tests/fixtures/conductor/task_design/task_design_template.md). task_design.md
sits beside task.toml, never under environment/, where the solver would see
it. FAIL when:

  - a Task Information or task milestone row is missing or still a <placeholder>,
    or the "## Task Information" / "### Task milestones" headings are missing;
  - the Task ID is not the task repository's name (when REPO is set, as in CI);
  - the task defines its own phases, a milestone is not headed M<n> · <result>,
    or two milestones share a number;
  - there are not one or two hard milestones, each a task milestone with a reason.

Cross-check against workstream.json, the only workstream document a Conductor
task has (workstreams.md is not accepted):

  - workstream.json is missing beside task.toml;
  - the Workstream row is not workstream.json's `name`;
  - the Catalog persona or Catalog workstream row does not start with the persona
    or workstream ID the repository name assigns (workstream.json's own IDs when
    REPO is unset);
  - a task milestone's Phase is not one of workstream.json's `phases`, or its From
    workstream milestone is neither one of its `milestones` (M<n>; WM<n> is read
    as M<n>) nor "new".

There is no Expert workstream ID row; one left in is ignored. workstream.json itself
is check-conductor-workstream-json.py's job; this check only reads it to
cross-check. Test names are check-milestone-tests.py's job.

Stdlib only. Contract: <script> <task-dir>; exit 0 pass; FAIL/Warning on stdout.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import _conductor_docs as cd
import _conductor_repo as cr

TASK_FIELDS = (
    "Task ID", "Task", "Workstream", "Catalog persona", "Catalog workstream",
    "Secondary tags", "Situation", "Why it is hard", "Hard milestones", "How it is solved", "How it is checked",
)
WM_ALIAS = re.compile(r"^WM(\d+)$")
# Headings the template lays the file out under.
TASK_HEADINGS = ("## Task Information", "### Task milestones")
M_FIELDS = ("Milestone", "Phase", "From workstream milestone", "The ask", "Pass criteria", "Easily missed", "Test")
MILESTONE_HEADER = re.compile(r"^M(\d+)\s*·\s*(\S.*)$")
SITUATION_MIN_WORDS = 40

fails: list[str] = []
warns: list[str] = []


def require(table: dict[str, str], fields: tuple[str, ...], where: str) -> None:
    for f in fields:
        v = table.get(f, "").strip()
        if not v:
            fails.append(f"{where}: missing or empty field '{f}'")
        elif left := cd.placeholder(v):
            fails.append(f"{where}: field '{f}' still holds a template placeholder ({left})")


def json_stream(ws: dict) -> dict:
    """workstream.json's phase IDs, and each milestone ID -> its Phase."""
    phases = [str(p.get("id", "")).strip() for p in ws.get("phases") or [] if isinstance(p, dict)]
    milestones = {str(m.get("id", "")).strip(): {"Phase": str(m.get("phase", "")).strip()}
                  for m in ws.get("milestones") or [] if isinstance(m, dict)}
    return {"phases": phases, "milestones": milestones}


def check_catalog_row(info: dict[str, str], field: str, want_id: str, want_name: str, source: str) -> None:
    """A Catalog persona / Catalog workstream row is '<ID> · <name>'; the ID must be the assigned one."""
    value = info.get(field, "").strip()
    if not value or cd.placeholder(value) or not want_id:
        return
    got = cd.record_id(value)
    if got != want_id:
        fails.append(f"task_design.md {field} '{value}' is not {want_id}"
                     f"{f' ({want_name})' if want_name else ''}, the one {source} assigns")
        return
    name = value.split("·", 1)[1].strip() if "·" in value else ""
    if name and want_name and name.casefold() != want_name.casefold():
        warns.append(f"task_design.md {field} names {want_id} '{name}'; the catalog calls it '{want_name}'")


def main(task_dir: Path) -> int:
    path = task_dir / "task_design.md"
    if not path.is_file() or path.is_symlink():
        fails.append("task_design.md is missing beside task.toml (Conductor tasks commit it at the task root)")
    for leaked in (task_dir / "environment").rglob("task_design.md") if (task_dir / "environment").is_dir() else ():
        fails.append(f"{leaked.relative_to(task_dir)}: task_design.md is inside environment/, so the agent can read the task design")
    if not path.is_file():
        return report()

    td_tables = cd.tables(path.read_text(encoding="utf-8"))
    json_path = task_dir / "workstream.json"
    ws_json = None
    if not json_path.is_file():
        fails.append("workstream.json is missing beside task.toml, so task_design.md cannot be cross-checked "
                     "(Conductor tasks use workstream.json only; workstreams.md is not accepted)")
    else:
        try:
            ws_json = json.loads(json_path.read_text(encoding="utf-8"))
            if not isinstance(ws_json, dict):
                raise ValueError("top level is not an object")
        except (ValueError, UnicodeDecodeError) as e:
            ws_json = None
            warns.append(f"workstream.json could not be read ({e}), so task_design.md is not cross-checked; "
                         "check-conductor-workstream-json.py reports the file itself")

    td_text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S)
    for heading in TASK_HEADINGS:
        if not re.search(rf"^{re.escape(heading)}\s*$", td_text, re.M):
            fails.append(f"task_design.md has no '{heading}' heading (see the task_design.md template)")

    info = cd.task_info(td_tables)
    if info is None:
        fails.append("task_design.md: no Task Information table (Task ID, Task, Workstream, ...)")
        return report()
    require(info, TASK_FIELDS, "task_design.md Task Information")
    if len(info.get("Situation", "").split()) < SITUATION_MIN_WORDS:
        warns.append(f"task_design.md Situation is under {SITUATION_MIN_WORDS} words; reviewers expect the starting workspace and deliverable")

    repo = (os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY") or "").rsplit("/", 1)[-1]
    if repo and info.get("Task ID", "").strip() != repo:
        fails.append(f"task_design.md Task ID '{info.get('Task ID', '')}' is not this repository's name '{repo}'")

    ws_id = "workstream.json"
    stream = None
    if ws_json is not None:
        stream = json_stream(ws_json)
        name = str(ws_json.get("name", "")).strip()
        if name and not cd.placeholder(name) and info.get("Workstream", "").strip() != name:
            fails.append(f"task_design.md Workstream '{info.get('Workstream', '')}' does not match workstream.json name '{name}'")
        assigned = cr.resolve(repo) if repo else None
        if assigned:
            want = (assigned.persona_id, assigned.persona, assigned.workstream_id, assigned.workstream)
            source = "the repository name"
        else:
            pid, wid = str(ws_json.get("persona", "")).strip(), str(ws_json.get("workstream", "")).strip()
            persona = next((p for p in cr.load_catalog() if p["persona_id"] == pid), None)
            wname = next((w["workstream"] for w in (persona or {}).get("workstreams", []) if w["workstream_id"] == wid), "")
            want = (pid, (persona or {}).get("persona", ""), wid, wname)
            source = "workstream.json"
        check_catalog_row(info, "Catalog persona", want[0], want[1], source)
        check_catalog_row(info, "Catalog workstream", want[2], want[3], source)

    if any("Phase" in t and "Goal" in t for t in td_tables):
        fails.append("task_design.md defines its own phase table; tasks use the workstream's phase IDs")

    milestones = cd.task_milestones(td_tables)
    if not milestones:
        fails.append("task_design.md: no task milestone tables ('| Milestone | M1 · ... |')")
    numbers = []
    for t in td_tables:
        if "Milestone" in t and "Pass criteria" in t:
            m = MILESTONE_HEADER.match(t["Milestone"].strip())
            if not m:
                fails.append(f"task_design.md milestone '{t['Milestone']}' is not written 'M<n> · <result>'")
            else:
                numbers.append(int(m.group(1)))
    dupes = sorted({n for n in numbers if numbers.count(n) > 1})
    if dupes:
        fails.append(f"task_design.md numbers more than one milestone {', '.join(f'M{n}' for n in dupes)}")
    if numbers and sorted(set(numbers)) != list(range(1, len(set(numbers)) + 1)):
        warns.append(f"task_design.md milestones are {', '.join(f'M{n}' for n in sorted(set(numbers)))}; the template numbers them M1, M2, ... with no gaps")
    for mid, t in milestones.items():
        where = f"task_design.md milestone {mid}"
        require(t, M_FIELDS, where)
        if stream is None:
            continue
        wm = cd.record_id(t.get("From workstream milestone", ""))
        if alias := WM_ALIAS.match(wm):
            wm = f"M{alias.group(1)}"  # workstream.json numbers its milestones M<n>; older designs wrote WM<n>
        if wm.lower() == "new":
            pass  # The template marks a milestone with no workstream source "new"
        elif wm and wm not in stream["milestones"]:
            fails.append(f"{where}: from workstream milestone {wm}, which {ws_id} does not define")
        ph = cd.record_id(t.get("Phase", ""))
        if ph and ph not in stream["phases"]:
            fails.append(f"{where}: phase {ph}, which {ws_id} does not define")
        elif wm in stream["milestones"] and ph != cd.record_id(stream["milestones"][wm].get("Phase", "")):
            warns.append(f"{where}: phase {ph} differs from {wm}'s phase {cd.record_id(stream['milestones'][wm].get('Phase', ''))}")

    hard = list(dict.fromkeys(re.findall(r"\bM\d+\b", info.get("Hard milestones", ""))))
    if not 1 <= len(hard) <= 2:
        fails.append(f"task_design.md Hard milestones names {len(hard)} milestones; the task_design.md template requires one or two")
    for h in hard:
        if h not in milestones:
            fails.append(f"task_design.md Hard milestones cites {h}, which is not a task milestone")
    # The template asks for "M2: <why it is hard>" per hard milestone.
    parts = re.split(r"\b(M\d+)\b", info.get("Hard milestones", ""))
    for h, reason in zip(parts[1::2], parts[2::2]):
        if len(re.sub(r"^[\s:·,;-]+", "", reason).split()) < 3:
            fails.append(f"task_design.md Hard milestones gives no reason why {h} is hard (write '{h}: <why>')")

    return report()


def report() -> int:
    for w in warns:
        print(f"Warning {w}")
    for f in fails:
        print(f"FAIL {f}")
    if not fails:
        print("task_design.md present, follows the template, and matches its workstream")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check-conductor-task-design.py <task-dir>")
    sys.exit(main(Path(sys.argv[1])))
