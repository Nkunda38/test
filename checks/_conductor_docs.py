"""Parse a Conductor task's task_design.md.

The file is written as runs of two-column markdown tables, one table per
record: the header row is itself the record's first key/value pair
(``| Milestone | M1 · ... |``) and every later row adds one field. Tables are
separated by a blank line, a heading, or prose. HTML comments are dropped.

Stdlib only; imported by the Conductor static checks beside it.
"""

from __future__ import annotations

import re

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_SEPARATOR = re.compile(r"^\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|$")
# An ID may be dotted, as the client's persona ids are (F3.P04): each part a letter, then letters,
# digits or dashes, ending in a digit.
_ID = re.compile(r"^([A-Z][A-Z0-9-]*\d(?:\.[A-Z][A-Z0-9-]*\d)*)\b")
# The template writes every value to fill in as <...> or <what goes here>, between words, never
# right after one. So vector<int> and Map<String, Object> are code, a < before a space, digit or
# sign is a comparison, a one-letter <x> is notation, <br> and the other inline HTML tags are
# markup, and anything in a `code span` is code. The word tokens match in upper case only:
# "Replace the old constraint" or "todo" in prose is not a placeholder; REPLACE-with-... still is.
_CODE_SPAN = re.compile(r"`[^`\n]+`")
_PLACEHOLDER = re.compile(
    r"(?<![\w<])<(?!/?(?i:br|b|i|em|strong|code|sub|sup|span|p|ul|ol|li|a)\b)(?:\.\.\.|[A-Za-z][^<>\n]+)>"
    r"|\bREPLACE\b|\bTODO\b|\bTBD\b|\bX{3,}\b|\{\{.*?\}\}")


def _cells(line: str) -> tuple[str, str] | None:
    parts = [p.strip() for p in line.strip().strip("|").split("|")]
    if len(parts) < 2:
        return None
    return parts[0], "|".join(parts[1:]).strip()


def tables(text: str) -> list[dict[str, str]]:
    """Every two-column table in ``text`` as an ordered key -> value dict."""
    out: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for raw in _COMMENT.sub("", text).splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            cur = None
            continue
        if _SEPARATOR.match(line):
            continue
        kv = _cells(line)
        if kv is None:
            continue
        if cur is None:
            cur = {}
            out.append(cur)
        cur.setdefault(kv[0], kv[1])
    return out


def record_id(value: str) -> str:
    """``"M2 · Every signal ..."`` -> ``"M2"``; ``"F3.P04 · Digital ..."`` -> ``"F3.P04"``; ``"EXP-R7K2-WS1"`` -> itself."""
    m = _ID.match(value.strip())
    return m.group(1) if m else value.strip()


def placeholder(value: str) -> str | None:
    """The first template placeholder left in ``value`` (``<...>``, ``<what goes here>``, REPLACE, ...), or None."""
    m = _PLACEHOLDER.search(_CODE_SPAN.sub(" ", value))
    return m.group(0) if m else None


def task_milestones(td_tables: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {record_id(t["Milestone"]): t for t in td_tables if "Milestone" in t and "Pass criteria" in t}


def task_info(td_tables: list[dict[str, str]]) -> dict[str, str] | None:
    # Found by Task ID: there is no Expert workstream ID row.
    return next((t for t in td_tables if "Task ID" in t and "Task" in t), None)
