#!/usr/bin/env python3
"""Validate that [metadata].subcategory is present and optionally recommend canonical spelling.

    check-subcategory.py <task_dir>

Subcategories are intentionally an open set. The taxonomy is used only to recommend canonical
spelling for known values; adding a legitimate subdomain must not require a CI code change.
"""
import os
import re
import sys

try:
    import tomllib
except ModuleNotFoundError:  # py<3.11
    import tomli as tomllib  # type: ignore

VALID_DOMAINS = {"Science", "Software", "ML", "Operations", "Security", "Hardware", "Media"}


def load_taxonomy(path):
    """Parse '### <Domain>' sections and their '- **<Subdomain>**' bullets."""
    domains, cur = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^###\s+(.+?)\s*$", line)
            if m:
                cur = m.group(1).strip()
                if cur in VALID_DOMAINS:
                    domains[cur] = []
                else:
                    cur = None  # ignore non-domain headers (e.g. "Adding a domain…")
                continue
            m = re.match(r"^-\s+\*\*(.+?)\*\*", line)
            if m and cur:
                domains[cur].append(m.group(1).strip())
    return domains


def main():
    if len(sys.argv) < 2:
        print("usage: check-subcategory.py <task_dir>")
        return 0
    task_dir = sys.argv[1]
    toml = os.path.join(task_dir, "task.toml")
    tax = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "TAXONOMY.md")
    if not os.path.isfile(toml):
        print(f"FAIL {task_dir}: missing task.toml")
        return 1
    if not os.path.isfile(tax):
        print(f"FAIL: docs/TAXONOMY.md not found (expected at {tax})")
        return 1
    domains = load_taxonomy(tax)
    try:
        data = tomllib.load(open(toml, "rb"))
    except Exception as e:
        print(f"FAIL {toml}: invalid TOML: {e}")
        return 1

    md = data.get("metadata") or {}
    cat = str(md.get("category") or "").strip()
    sub = str(md.get("subcategory") or "").strip()

    if not sub:
        print(f"FAIL {toml}: [metadata].subcategory is empty — set it to a subdomain from docs/TAXONOMY.md")
        return 1

    if cat not in domains:
        # Category validity belongs to check-task-fields. Avoid contradicting it
        # with a second, closed-subcategory policy here.
        print(f'PASS (category "{cat}" is validated by check-task-fields; subcategory "{sub}" is non-empty)')
        return 0

    subs = domains[cat]
    if sub in subs:
        print(f"PASS {task_dir}: {cat} / {sub}")
        return 0
    ci = [s for s in subs if s.lower() == sub.lower()]
    if ci:
        print(f'Warning subcategory "{sub}" should use the canonical spelling "{ci[0]}"')
        print(f"PASS {task_dir}: {cat} / {ci[0]}")
        return 0
    print(f'PASS {task_dir}: {cat} / {sub} (open subcategory)')
    return 0


if __name__ == "__main__":
    sys.exit(main())
