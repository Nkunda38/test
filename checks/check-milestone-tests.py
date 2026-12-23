#!/usr/bin/env python3
"""Every task milestone names one test, and every test names one task milestone.

Follows Conductor's task_design.md template (td-template-0.3): each Test row is
test_<milestone-id>_<description>, every task milestone names its test, and
every test name identifies a milestone:

  1. each milestone's Test row names exactly one test;
  2. that test is named test_<milestone-id>_<description> for that milestone,
     e.g. test_M3_output_contract;
  3. the test exists under tests/ (a ``def test_...`` in a Python file, or the
     name appearing in any other test file);
  4. no two milestones name the same test;
  5. every Python test function under tests/ is the Test of exactly one
     milestone, spelled exactly as in that milestone's Test row.

A test whose docstring or comments name a different milestone than its own is a
Warning, as is a test with no milestone comment at all; the template does not
require comments.
"""

from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

import _conductor_docs as cd

MID = re.compile(r"\bM\d+\b")
ABOVE_LINES = 3


def comments_by_line(src: str) -> dict[int, str]:
    out: dict[int, str] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                out[tok.start[0]] = tok.string
    except (tokenize.TokenError, IndentationError):
        pass
    return out


def python_tests(path: Path) -> dict[str, set[str]]:
    """test function name -> milestone IDs named in its docstring / comments."""
    src = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return {}
    comments = comments_by_line(src)
    out: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith("test"):
            continue
        text = ast.get_docstring(node) or ""
        first = min([d.lineno for d in node.decorator_list] + [node.lineno])
        lines = range(first - ABOVE_LINES, (node.end_lineno or node.lineno) + 1)
        text += " " + " ".join(comments[n] for n in lines if n in comments)
        out[node.name] = set(MID.findall(text))
    return out


def other_tests(path: Path, name: str) -> set[str] | None:
    """For non-Python test files: IDs in the lines just above the first mention of ``name``."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if re.search(rf"\b{re.escape(name)}\b", line):
            return set(MID.findall(" ".join(lines[max(0, i - ABOVE_LINES):i + 1])))
    return None


def main(task_dir: Path) -> int:
    fails: list[str] = []
    warns: list[str] = []
    if not (task_dir / "task_design.md").is_file():
        print("FAIL task_design.md is missing, so no milestone can be matched to a test")
        return 1
    td = cd.tables((task_dir / "task_design.md").read_text(encoding="utf-8"))
    milestones = cd.task_milestones(td)
    info = cd.task_info(td) or {}
    hard = set(re.findall(r"\bM\d+\b", info.get("Hard milestones", "")))
    if not milestones:
        print("FAIL task_design.md has no task milestones to match to tests")
        return 1

    tests_dir = task_dir / "tests"
    files = [p for p in tests_dir.rglob("*") if p.is_file()] if tests_dir.is_dir() else []
    py: dict[str, tuple[Path, set[str]]] = {}
    for p in files:
        if p.suffix == ".py":
            for name, ids in python_tests(p).items():
                py.setdefault(name, (p, ids))

    claimed: dict[str, list[str]] = {}
    for mid, t in milestones.items():
        names = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", t.get("Test", "").replace("`", ""))
        names = [n for n in names if n.startswith("test")]
        if not names:
            fails.append(f"{mid}: task_design.md Test field names no test function")
            continue
        if len(names) > 1:
            fails.append(f"{mid}: Test names {len(names)} tests ({', '.join(names)}); each milestone names exactly one")
        for name in names:
            claimed.setdefault(name, []).append(mid)
            if not re.match(rf"test_{mid}_\w+$", name):
                fails.append(f"{mid}: test '{name}' is not named test_{mid}_<description>")
            if name in py:
                path, ids = py[name]
            else:
                path, ids = None, None
                for p in files:
                    if p.suffix != ".py" and (found := other_tests(p, name)) is not None:
                        path, ids = p, found
                        break
            if path is None:
                fails.append(f"{mid}: test '{name}' named in task_design.md is not defined under tests/")
            elif not ids:
                warns.append(f"{mid}: {path.relative_to(task_dir)}::{name} has no milestone comment (optional)")
            elif mid not in ids:
                warns.append(f"{mid}: {path.relative_to(task_dir)}::{name} is commented as {', '.join(sorted(ids))}, not {mid}")

    for name, mids in claimed.items():
        if len(mids) > 1:
            kind = "each hard milestone needs a dedicated test" if hard & set(mids) else "every test names one task milestone"
            fails.append(f"{name} is the Test of {', '.join(mids)}; {kind}")

    for name, (path, ids) in sorted(py.items()):
        if name in claimed:
            continue
        m = re.match(r"test_(M\d+)_", name)
        if not m or m.group(1) not in milestones:
            fails.append(f"{path.relative_to(task_dir)}::{name} does not identify a task milestone (name it test_<M-id>_<description>)")
        else:
            fails.append(f"{path.relative_to(task_dir)}::{name} is not {m.group(1)}'s Test in task_design.md "
                         f"(its Test row names {milestones[m.group(1)].get('Test', '').strip() or 'nothing'})")
        for i in sorted(ids - milestones.keys()):
            warns.append(f"{path.relative_to(task_dir)}::{name} cites {i}, which task_design.md does not define")

    for w in warns:
        print(f"Warning {w}")
    for f in fails:
        print(f"FAIL {f}")
    if not fails:
        print(f"All {len(milestones)} task milestones map one-to-one to their tests")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check-milestone-tests.py <task-dir>")
    sys.exit(main(Path(sys.argv[1])))
