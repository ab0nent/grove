"""Unified-diff parser for the diff viewer. Pure functions, no subprocess."""

from __future__ import annotations

import difflib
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


@dataclass(slots=True)
class Run:
    """A block of consecutive removed lines followed by consecutive added lines."""

    dels: list[DiffLine] = field(default_factory=list)
    adds: list[DiffLine] = field(default_factory=list)


def hunk_segments(hunk: Hunk) -> list[DiffLine | Run]:
    """Group a hunk's lines: context/meta lines stay single, del/add runs pair up.

    Both the unified and the side-by-side renderer work from this structure —
    it is what lets del/add lines be matched for intraline highlighting.
    """
    segments: list[DiffLine | Run] = []
    lines = hunk.lines
    i = 0
    while i < len(lines):
        if lines[i].kind in ("del", "add"):
            run = Run()
            while i < len(lines) and lines[i].kind == "del":
                run.dels.append(lines[i])
                i += 1
            while i < len(lines) and lines[i].kind == "add":
                run.adds.append(lines[i])
                i += 1
            segments.append(run)
        else:
            segments.append(lines[i])
            i += 1
    return segments


def intraline_spans(
    old: str, new: str
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]] | None:
    """Character spans that differ between two similar lines, or None if the
    lines are too different for word-level highlighting to make sense."""
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    if matcher.ratio() < 0.5:
        return None
    old_spans: list[tuple[int, int]] = []
    new_spans: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete") and i2 > i1:
            old_spans.append((i1, i2))
        if tag in ("replace", "insert") and j2 > j1:
            new_spans.append((j1, j2))
    return old_spans, new_spans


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
