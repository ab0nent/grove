"""Parser for ``git status --porcelain=v2 -z`` output. Pure functions, no subprocess."""

from __future__ import annotations

from grove.git.models import WorkingChange


def _combined(xy: str) -> str:
    """Collapse index/worktree status pair into one letter, index side winning."""
    x, y = xy[0], xy[1]
    return x if x != "." else y


def parse_status(output: str) -> list[WorkingChange]:
    tokens = output.split("\0")
    changes: list[WorkingChange] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.startswith("1 "):
            parts = token.split(" ", 8)
            changes.append(WorkingChange(status=_combined(parts[1]), path=parts[8]))
        elif token.startswith("2 "):
            # rename/copy: "2 XY sub mH mI mW hH hI Xscore path" NUL origpath
            parts = token.split(" ", 9)
            i += 1
            changes.append(WorkingChange(status="R", path=parts[9], old_path=tokens[i]))
        elif token.startswith("? "):
            changes.append(WorkingChange(status="?", path=token[2:]))
        elif token.startswith("u "):
            parts = token.split(" ", 10)
            changes.append(WorkingChange(status="U", path=parts[10]))
        i += 1
    return sorted(changes, key=lambda c: c.path)
