"""Parser for zero-context (``-U0``) unified diff hunk headers into per-line
change markers. Pure functions, no subprocess.

With zero context lines every hunk header describes exactly the changed
lines, so the body never needs parsing: ``+c,d`` spans are the new-file
lines that were added (``-a,0``) or modified, and a ``+c,0`` hunk is a pure
deletion sitting *after* new-file line ``c``. Feeds the Explorer editor's
change-marker gutter.
"""

from __future__ import annotations

import re

_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

ADDED = "A"
MODIFIED = "M"
DELETED_BELOW = "D"
"""Lines were deleted immediately below this line."""
DELETED_ABOVE = "T"
"""Lines were deleted above the first line (a deletion at the very top)."""


def parse_line_markers(diff: str) -> dict[int, str]:
    """Map 1-based new-file line numbers to a change marker.

    ``-U0`` merges adjacent changes into one hunk, so a pure-deletion hunk
    can only ever anchor to an unchanged line — but ``setdefault`` keeps
    added/modified authoritative should the two ever meet at a boundary.
    """
    markers: dict[int, str] = {}
    for line in diff.splitlines():
        match = _HUNK.match(line)
        if match is None:
            continue
        old_count = int(match.group(1)) if match.group(1) is not None else 1
        new_start = int(match.group(2))
        new_count = int(match.group(3)) if match.group(3) is not None else 1
        if new_count == 0:
            # pure deletion: with -U0, new_start is the line *before* the gap
            if new_start == 0:
                markers.setdefault(1, DELETED_ABOVE)
            else:
                markers.setdefault(new_start, DELETED_BELOW)
            continue
        kind = ADDED if old_count == 0 else MODIFIED
        for number in range(new_start, new_start + new_count):
            markers[number] = kind
    return markers
