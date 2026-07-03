"""Lane assignment for the commit graph.

Commits must be fed in ``--topo-order`` (children before parents). The builder
keeps its lane state between calls, so the log can be loaded in chunks and the
graph stays continuous.
"""

from __future__ import annotations

from dataclasses import dataclass

from grove.git.models import Commit


@dataclass(frozen=True, slots=True)
class GraphRow:
    commit: Commit
    lane: int
    """Column of the commit node."""
    above: tuple[bool, ...]
    """Per column: a line comes into this row from above."""
    below: tuple[bool, ...]
    """Per column: a line continues below this row."""
    closed: tuple[int, ...]
    """Columns whose line ends by converging into this commit (merged children)."""
    opened: tuple[int, ...]
    """Columns receiving a line for this commit's extra parents."""

    @property
    def width(self) -> int:
        return max(len(self.above), len(self.below), self.lane + 1)


class GraphBuilder:
    """Assigns a lane to each commit, one row per commit.

    Each active lane holds the sha of the parent commit it is waiting for.
    """

    def __init__(self) -> None:
        self._lanes: list[str | None] = []

    def add(self, commits: list[Commit]) -> list[GraphRow]:
        rows: list[GraphRow] = []
        for commit in commits:
            rows.append(self._place(commit))
        return rows

    def _place(self, commit: Commit) -> GraphRow:
        lanes = self._lanes
        before = list(lanes)

        waiting = [i for i, sha in enumerate(lanes) if sha == commit.sha]
        if waiting:
            lane = waiting[0]
            closed = waiting[1:]
        else:
            lane = self._allocate()
            closed = []

        for i in closed:
            lanes[i] = None

        opened: list[int] = []
        if commit.parents:
            lanes[lane] = commit.parents[0]
            for parent in commit.parents[1:]:
                existing = self._find_lane(parent, exclude=lane)
                if existing is not None:
                    opened.append(existing)
                else:
                    slot = self._allocate()
                    lanes[slot] = parent
                    opened.append(slot)
        else:
            lanes[lane] = None

        while lanes and lanes[-1] is None:
            lanes.pop()

        width = max(len(before), len(lanes), lane + 1)
        above = tuple(i < len(before) and before[i] is not None for i in range(width))
        below = tuple(i < len(lanes) and lanes[i] is not None for i in range(width))
        return GraphRow(
            commit=commit,
            lane=lane,
            above=above,
            below=below,
            closed=tuple(closed),
            opened=tuple(opened),
        )

    def _allocate(self) -> int:
        for i, sha in enumerate(self._lanes):
            if sha is None:
                return i
        self._lanes.append(None)
        return len(self._lanes) - 1

    def _find_lane(self, sha: str, *, exclude: int) -> int | None:
        for i, waiting in enumerate(self._lanes):
            if i != exclude and waiting == sha:
                return i
        return None
