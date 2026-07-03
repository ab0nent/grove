"""Unified-diff parser for the diff viewer. Pure functions, no subprocess."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass(frozen=True, slots=True)
class DiffLine:
    kind: str
    """One of ``context`` | ``add`` | ``del`` | ``meta``."""
    old: int | None
    new: int | None
    text: str


@dataclass(slots=True)
class Hunk:
    header: str
    lines: list[DiffLine] = field(default_factory=list)


@dataclass(slots=True)
class FileDiff:
    hunks: list[Hunk] = field(default_factory=list)
    is_binary: bool = False

    @property
    def stats(self) -> tuple[int, int]:
        added = sum(1 for h in self.hunks for line in h.lines if line.kind == "add")
        removed = sum(1 for h in self.hunks for line in h.lines if line.kind == "del")
        return added, removed


def parse_diff(text: str) -> FileDiff:
    diff = FileDiff()
    hunk: Hunk | None = None
    old = new = 0
    for line in text.splitlines():
        if line.startswith("Binary files"):
            diff.is_binary = True
            continue
        match = HUNK_HEADER.match(line)
        if match:
            hunk = Hunk(header=line)
            diff.hunks.append(hunk)
            old, new = int(match.group(1)), int(match.group(3))
            continue
        if hunk is None:
            continue  # file header: diff --git / index / --- / +++ / rename from ...
        if line.startswith("+"):
            hunk.lines.append(DiffLine("add", None, new, line[1:]))
            new += 1
        elif line.startswith("-"):
            hunk.lines.append(DiffLine("del", old, None, line[1:]))
            old += 1
        elif line.startswith("\\"):
            hunk.lines.append(DiffLine("meta", None, None, line))
        else:
            hunk.lines.append(DiffLine("context", old, new, line[1:] if line else ""))
            old += 1
            new += 1
    return diff
