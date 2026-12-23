#!/bin/bash

# Get list of files to check
# Arguments: task directories (e.g., tasks/my-task) or no args to check all
if [ $# -eq 0 ]; then
    FILES_TO_CHECK=$(find tasks -type f -name "Dockerfile")
else
    FILES_TO_CHECK=""
    for task_dir in "$@"; do
        if [ -d "$task_dir" ] && [ -f "$task_dir/environment/Dockerfile" ]; then
            FILES_TO_CHECK="$FILES_TO_CHECK $task_dir/environment/Dockerfile"
        fi
    done
fi

if [ -z "$FILES_TO_CHECK" ]; then
    echo "No Dockerfiles to check"
    exit 0
fi

FAILED=0
for file in $FILES_TO_CHECK; do
    if [ ! -f "$file" ]; then
        continue
    fi

    # Parse COPY/ADD rather than grepping the complete instruction: the final
    # argument is a destination and must not be mistaken for leaked source
    # content merely because it is named /app/tests or /app/solution.
    matches=$(python3 - "$file" <<'PY'
import json
import re
import shlex
import sys
from pathlib import PurePosixPath


def logical_lines(text):
    pending = ""
    start = 0
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.rstrip()
        if not pending:
            start = number
        pending += stripped[:-1] + " " if stripped.endswith("\\") else stripped
        if not stripped.endswith("\\"):
            yield start, pending
            pending = ""
    if pending:
        yield start, pending


def sources(argument_text):
    # Docker flags precede both shell-form and JSON-form arguments. Strip only
    # the flag prefix so a JSON array remains intact for structured parsing.
    remaining = argument_text.lstrip()
    flag = re.compile(r"^--[a-z0-9-]+(?:=\S+)?\s+", re.IGNORECASE)
    while remaining.startswith("--"):
        if remaining == "--" or remaining.startswith("-- "):
            remaining = remaining[2:].lstrip()
            break
        match = flag.match(remaining)
        if not match:
            break
        remaining = remaining[match.end():].lstrip()

    if remaining.startswith("["):
        try:
            # raw_decode accepts a Docker trailing comment without weakening
            # parsing of the array itself.
            values, _ = json.JSONDecoder().raw_decode(remaining)
        except json.JSONDecodeError:
            return []
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            return []
    else:
        try:
            values = shlex.split(remaining, comments=True)
        except ValueError:
            return []
    return values[:-1] if len(values) >= 2 else []


def is_forbidden(source):
    if re.match(r"^[a-z][a-z0-9+.-]*://", source, re.IGNORECASE):
        return False
    parts = [part.lower() for part in PurePosixPath(source.replace("\\", "/")).parts if part not in (".", "/")]
    return any(part in {"solution", "tests"} or part.startswith("test_") for part in parts)


path = sys.argv[1]
text = open(path, encoding="utf-8").read()
for line_number, line in logical_lines(text):
    match = re.match(r"^\s*(?:COPY|ADD)\s+(.+)$", line, re.IGNORECASE)
    if not match:
        continue
    blocked = [source for source in sources(match.group(1)) if is_forbidden(source)]
    if blocked:
        print(f"{line_number}:{', '.join(blocked)}")
PY
)
    if [ -n "$matches" ]; then
        echo "FAIL $file: Dockerfiles must not COPY/ADD solution or test sources: $matches"
        FAILED=1
    fi
done

exit $FAILED
