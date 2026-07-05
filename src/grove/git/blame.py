"""Parser for ``git blame --line-porcelain`` output. Pure functions, no subprocess."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from grove.git.models import BlameLine

# 40 hex chars in a SHA-1 repo, 64 in a SHA-256 (objectFormat=sha256) one
_HEADER = re.compile(r"^[0-9a-f]{40,64} \d+ (\d+)")


def _author_zone(tz: str | None) -> timezone | None:
    """``author-tz`` offset (``+0300`` / ``-0730``) as a fixed-offset timezone."""
    if tz is None or len(tz) != 5 or tz[0] not in "+-" or not tz[1:].isdigit():
        return None
    offset = timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5]))
    return timezone(offset if tz[0] == "+" else -offset)


def parse_blame(output: str) -> dict[int, BlameLine]:
    """Map final (current-file) line numbers to their last-touching commit.

    Dates carry the author's timezone (from ``author-tz``), so annotations
    show the time the line was written in the author's zone, like the log.
    """
    result: dict[int, BlameLine] = {}
    sha = author = tz = None
    timestamp = 0
    line_number: int | None = None
    for line in output.splitlines():
        if line.startswith("\t"):  # the content line terminates one record
            if line_number is not None and sha is not None:
                result[line_number] = BlameLine(
                    sha=sha,
                    author=author or "?",
                    authored_at=datetime.fromtimestamp(timestamp, _author_zone(tz)),
                )
            line_number = None
            continue
        match = _HEADER.match(line)
        if match:
            sha = line.split(" ", 1)[0]
            line_number = int(match.group(1))
            tz = None  # --line-porcelain repeats headers per line; don't carry over
        elif line.startswith("author "):
            author = line[len("author "):]
        elif line.startswith("author-time "):
            timestamp = int(line[len("author-time "):])
        elif line.startswith("author-tz "):
            tz = line[len("author-tz "):]
    return result
