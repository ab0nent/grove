"""Parser for ``git blame --line-porcelain`` output. Pure functions, no subprocess."""

from __future__ import annotations

import re
from datetime import datetime

from grove.git.models import BlameLine

# 40 hex chars in a SHA-1 repo, 64 in a SHA-256 (objectFormat=sha256) one
_HEADER = re.compile(r"^[0-9a-f]{40,64} \d+ (\d+)")


def parse_blame(output: str) -> dict[int, BlameLine]:
    """Map final (current-file) line numbers to their last-touching commit."""
    result: dict[int, BlameLine] = {}
    sha = author = None
    timestamp = 0
    line_number: int | None = None
    for line in output.splitlines():
        if line.startswith("\t"):  # the content line terminates one record
            if line_number is not None and sha is not None:
                result[line_number] = BlameLine(
                    sha=sha,
                    author=author or "?",
                    authored_at=datetime.fromtimestamp(timestamp),
                )
            line_number = None
            continue
        match = _HEADER.match(line)
        if match:
            sha = line.split(" ", 1)[0]
            line_number = int(match.group(1))
        elif line.startswith("author "):
            author = line[len("author "):]
        elif line.startswith("author-time "):
            timestamp = int(line[len("author-time "):])
    return result
