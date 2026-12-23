"""The persona and workstream a Conductor task is assigned, read from its repository's name.

A Conductor task repository is named for its assignment: the persona and workstream names
from conductor_personas.json in lower dash case, then the hashes, for example
backend-engineering-service-design-0a3a71a5-fa2952f0f97b (P01 W1). A rubric task adds rubric- in
front and a v2 task adds v2- in front, after any rubric-: rubric-v2-ml-infrastructure-model-quantization-
3460bd69-<hash> is F2.P03 W2. Anything may stand before the assignment, but nothing may stand between the
persona and the workstream. The fellow cannot rename
the repository, so its name is the assignment; task.toml and workstream.json only restate it.

Stdlib only, Python 3.9+.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

CATALOG_PATH = Path(__file__).resolve().parent / "conductor_personas.json"
EXAMPLE = "backend-engineering-service-design-0a3a71a5-fa2952f0f97b"


@dataclass(frozen=True)
class Assignment:
    persona_id: str
    persona: str
    description: str
    workstream_id: str
    workstream: str
    workstreams: Tuple[Tuple[str, str], ...]  # (id, name) of every workstream of the persona


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def load_catalog(path: Path = CATALOG_PATH) -> List[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["personas"]


def repo_name(explicit: str = "") -> str:
    """The task repository's name without its owner: `explicit`, else REPO or GITHUB_REPOSITORY."""
    full = explicit or os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY") or ""
    return full.strip().rsplit("/", 1)[-1]


def matches(name: str, catalog: Optional[List[dict]] = None) -> List[Assignment]:
    """Every catalog persona and workstream whose <persona>-<workstream> appears in `name` between dashes."""
    found = []
    for p in catalog if catalog is not None else load_catalog():
        streams = tuple((w["workstream_id"], w["workstream"]) for w in p["workstreams"])
        for wid, wname in streams:
            if re.search(rf"(?:^|-){re.escape(slug(p['persona']) + '-' + slug(wname))}(?:-|$)", name.lower()):
                found.append(Assignment(p["persona_id"], p["persona"], p.get("description", ""), wid, wname, streams))
    return found


def resolve(name: str, catalog: Optional[List[dict]] = None) -> Optional[Assignment]:
    """The one assignment `name` names, or None if it names none or more than one."""
    found = matches(name, catalog)
    return found[0] if len(found) == 1 else None
