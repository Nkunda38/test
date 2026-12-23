#!/usr/bin/env python3
"""Conductor proposal, JSON form: workstream.json beside task.toml.

Ported from conductor-qc-module/conductor-module/static_checks.py (its S1-S8). The repository
name carries the assignment as names in lower dash case (see _conductor_repo.py), not as
P<NN>-W<n> codes, and the check against profile.yaml is replaced by the check against
conductor_personas.json.

This check reads the repository name (REPO or GITHUB_REPOSITORY), workstream.json and task.toml.
task_design.md is checked for existence; its own checks are a separate step.

FAIL when:
  - the repository name does not name exactly one catalog persona and workstream;
  - task.toml, workstream.json or task_design.md is missing beside task.toml, or workstream.json
    sits under environment/ (the solver could read it);
  - a workstreams.md is present anywhere in the task: workstream.json is the only workstream
    document a Conductor task may have;
  - workstream.json is not valid JSON, or a required string, phase or milestone field is missing;
  - workstream.json's persona or workstream is not the one the repository name assigns;
  - the persona is not in the catalog, or the workstream is not one of that persona's workstreams;
  - phases and milestones do not agree (a milestone is in no phase or in two, depends_on runs
    forward, ids are malformed), or there are fewer than 2 milestones;
  - a template placeholder, a "hard milestone" label, an e-mail address or a phone number is left in.

Warning when no repository name is set (a local run), or when task.toml [metadata] names a
different persona or workstream.

Contract: <script> <task-dir>; exit 0 pass; FAIL / Warning lines on stdout.
Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Optional

import _conductor_repo as cr

TOP_STR = ["persona", "workstream", "who_i_am", "name", "description", "seniority_level", "how_often",
           "time_to_complete", "starts_from", "delivers"]
PHASE_STR = ["id", "name", "goal", "how_i_do_it", "before_moving_on"]
MS_STR = ["id", "result", "phase", "what_it_takes", "acceptance_criteria", "easily_missed", "effort"]

PHASE_ID = re.compile(r"^P\d+$")
MS_ID = re.compile(r"^M\d+$")
PLACEHOLDER = re.compile(r"^\s*<[^<>]{1,60}>\s*$")
MIN_MILESTONES = 2

fails: list[str] = []
warns: list[str] = []


def fail(check: str, msg: str) -> None:
    fails.append(f"{check}: {msg}")


def warn(check: str, msg: str) -> None:
    warns.append(f"{check}: {msg}")


def metadata_ids(toml_text: str) -> dict[str, str]:
    """persona and workstream from the [metadata] table of task.toml; only those two keys are read."""
    found: dict[str, str] = {}
    in_metadata = False
    for raw in toml_text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            header = line.split("#", 1)[0].strip()
            in_metadata = header == "[metadata]"
            continue
        if in_metadata:
            m = re.match(r'^(persona|workstream)\s*=\s*"([^"]*)"', line)
            if m:
                found[m.group(1)] = m.group(2).strip()
    return found


def missing_strings(obj: dict, fields: list[str], where: str) -> list[str]:
    return [f"{where}'{k}' missing or empty" for k in fields
            if not isinstance(obj.get(k), str) or not obj[k].strip()]


def strings_in(x, path: str = ""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from strings_in(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from strings_in(v, f"{path}[{i}]")
    elif isinstance(x, str):
        yield path, x


def check_files(task: Path) -> None:
    for name in ("task.toml", "workstream.json", "task_design.md"):
        if not (task / name).is_file():
            fail("S2", f"{name} is missing beside task.toml")
    env = task / "environment"
    if env.is_dir():
        for leaked in env.rglob("workstream.json"):
            fail("S2", f"{leaked.relative_to(task)} is inside environment/, where the solver can read it")
    for stray in sorted(task.rglob("workstreams.md")):
        fail("S2", f"{stray.relative_to(task)} is not allowed: Conductor tasks use workstream.json only; delete workstreams.md")


def check_repo_name(name: str) -> Optional[cr.Assignment]:
    """S1: the repository name assigns exactly one catalog persona and workstream."""
    if not name:
        warn("S1", "no repository name (REPO is unset), so the assignment is not checked; CI always sets it")
        return None
    found = cr.matches(name)
    if not found:
        fail("S1", f"repository name '{name}' names no catalog persona and workstream "
                   f"(expected <persona>-<workstream>-<hash> in lower dash case, e.g. {cr.EXAMPLE})")
    elif len(found) > 1:
        named = ", ".join(f"{a.persona_id} {a.workstream_id}" for a in found)
        fail("S1", f"repository name '{name}' names more than one persona and workstream ({named})")
    return found[0] if len(found) == 1 else None


def check_identity(assigned: Optional[cr.Assignment], ids: dict[str, str], ws: dict) -> None:
    """S4: workstream.json names the persona and workstream the repository name assigns."""
    jp, jw = str(ws.get("persona", "")).strip(), str(ws.get("workstream", "")).strip()
    if assigned:
        if jp != assigned.persona_id:
            fail("S4", f"workstream.json persona '{jp}' is not the repository's persona "
                       f"{assigned.persona_id} ({assigned.persona})")
        if jw != assigned.workstream_id:
            fail("S4", f"workstream.json workstream '{jw}' is not the repository's workstream "
                       f"{assigned.workstream_id} ({assigned.workstream})")
    want = (assigned.persona_id, assigned.workstream_id) if assigned else (jp, jw)
    source = "the repository name" if assigned else "workstream.json"
    for key, expected in zip(("persona", "workstream"), want):
        if ids.get(key) and ids[key] != expected:
            warn("S4", f"task.toml [metadata] {key} '{ids[key]}' differs from {source} ('{expected}'); "
                       f"the repository name is what the checks use")


def check_catalog(ws: dict) -> None:
    """S5: workstream.json's persona is in the catalog, and its workstream is one of that persona's."""
    jp, jw = str(ws.get("persona", "")).strip(), str(ws.get("workstream", "")).strip()
    catalog = {p["persona_id"]: p for p in cr.load_catalog()}
    if jp not in catalog:
        fail("S5", f"persona '{jp}' is not in the persona catalog ({', '.join(sorted(catalog))})")
        return
    names = [w["workstream_id"] for w in catalog[jp]["workstreams"]]
    if jw not in names:
        fail("S5", f"workstream '{jw}' is not one of {jp}'s workstreams ({', '.join(names)})")


def check_structure(ws: dict) -> bool:
    """S3: required fields and types. Returns False if the rest cannot be checked."""
    problems = missing_strings(ws, TOP_STR, "")
    for k in ("phases", "milestones"):
        if not isinstance(ws.get(k), list) or not ws[k]:
            problems.append(f"'{k}' missing or empty")
    if problems:
        fail("S3", "; ".join(problems[:12]))
        return False
    for i, p in enumerate(ws["phases"]):
        if not isinstance(p, dict):
            problems.append(f"phases[{i}] is not an object")
            continue
        problems += missing_strings(p, PHASE_STR, f"phases[{i}].")
        if not isinstance(p.get("milestones"), list) or not p["milestones"]:
            problems.append(f"phases[{i}].milestones missing or empty")
    for i, ms in enumerate(ws["milestones"]):
        if not isinstance(ms, dict):
            problems.append(f"milestones[{i}] is not an object")
            continue
        problems += missing_strings(ms, MS_STR, f"milestones[{i}].")
        if not isinstance(ms.get("depends_on"), list):
            problems.append(f"milestones[{i}].depends_on missing or not a list")
    if problems:
        fail("S3", "; ".join(problems[:12]))
        return False
    return True


def check_phases_and_milestones(ws: dict) -> None:
    """S6 / S7: every milestone sits in exactly one phase, depends_on runs forward, and there are enough."""
    errs6: list[str] = []
    errs7: list[str] = []
    ms_by: dict[str, dict] = {}
    for ms in ws["milestones"]:
        if not MS_ID.match(ms["id"]):
            errs7.append(f"milestone id '{ms['id']}' is not M<n>")
        if ms["id"] in ms_by:
            errs7.append(f"duplicate milestone id {ms['id']}")
        ms_by[ms["id"]] = ms
    order = [m["id"] for m in ws["milestones"]]
    ph_ids = [p["id"] for p in ws["phases"]]
    if len(set(ph_ids)) != len(ph_ids):
        errs6.append("duplicate phase ids")

    seen: dict[str, int] = {}
    for p in ws["phases"]:
        if not PHASE_ID.match(p["id"]):
            errs6.append(f"phase id '{p['id']}' is not P<n>")
        for mid in p["milestones"]:
            if mid not in ms_by:
                errs6.append(f"{p['id']} lists unknown milestone {mid}")
                continue
            if ms_by[mid]["phase"] != p["id"]:
                errs6.append(f"{p['id']} lists {mid} but {mid}.phase is {ms_by[mid]['phase']}")
            seen[mid] = seen.get(mid, 0) + 1
    for mid in order:
        if seen.get(mid, 0) != 1:
            errs6.append(f"{mid} appears in {seen.get(mid, 0)} phases (needs exactly 1)")
        if ms_by[mid]["phase"] not in ph_ids:
            errs6.append(f"{mid}.phase '{ms_by[mid]['phase']}' is not a phase")

    for i, mid in enumerate(order):
        for d in ms_by[mid]["depends_on"]:
            if d not in ms_by:
                errs7.append(f"{mid} depends on missing {d}")
            elif d in order and order.index(d) >= i:
                errs7.append(f"{mid} depends on later or same milestone {d}")
    if len(order) < MIN_MILESTONES:
        errs7.append(f"{len(order)} milestone(s); the spec needs at least {MIN_MILESTONES}")

    if errs6:
        fail("S6", "; ".join(errs6[:10]))
    if errs7:
        fail("S7", "; ".join(errs7[:10]))


def check_hygiene(ws: dict) -> None:
    """S8: no template text, no 'hard milestone' label, no e-mail or phone number."""
    errs: list[str] = []
    for path, s in strings_in(ws):
        if PLACEHOLDER.match(s) or re.search(r"\b(TODO|TBD|lorem ipsum)\b", s, re.I):
            errs.append(f"template text in {path}")
        if re.search(r"hard milestone", s, re.I):
            errs.append(f"'hard milestone' in {path} (a task term)")
        if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", s):
            errs.append(f"e-mail address in {path}")
        if re.search(r"(?<!\d)(\+?\d[\d\s().-]{8,}\d)(?!\d)", s) and re.search(r"(phone|tel|call|mobile)", s, re.I):
            errs.append(f"possible phone number in {path}")
    if errs:
        fail("S8", "; ".join(errs[:10]))


def report() -> int:
    for w in warns:
        print(f"Warning {w}")
    for f in fails:
        print(f"FAIL {f}")
    if not fails:
        print("workstream.json present, matches the repository's persona and workstream, and is complete")
    return 1 if fails else 0


def main(task_dir: str) -> int:
    task = Path(task_dir)
    assigned = check_repo_name(cr.repo_name())
    check_files(task)
    if not (task / "workstream.json").is_file() or not (task / "task.toml").is_file():
        return report()

    ids = metadata_ids((task / "task.toml").read_text(encoding="utf-8"))
    try:
        ws = json.loads((task / "workstream.json").read_text(encoding="utf-8"))
    except ValueError as e:
        fail("S3", f"workstream.json is not valid JSON: {e}")
        return report()
    if not isinstance(ws, dict):
        fail("S3", "top level of workstream.json is not an object")
        return report()

    check_identity(assigned, ids, ws)
    check_catalog(ws)
    if check_structure(ws):
        check_phases_and_milestones(ws)
        check_hygiene(ws)
    return report()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check-conductor-workstream-json.py <task-dir>")
    sys.exit(main(sys.argv[1]))
