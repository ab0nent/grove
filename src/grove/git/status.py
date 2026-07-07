"""Parser for ``git status --porcelain=v2 -z`` output. Pure functions, no subprocess."""

from __future__ import annotations

from grove.git.models import StagingChange, WorkingChange


def _combined(xy: str) -> str:
    """Collapse index/worktree status pair into one letter, index side winning."""
    x, y = xy[0], xy[1]
    return x if x != "." else y


def _is_generated_untracked(path: str) -> bool:
    parts = path.split("/")
    return ".pycache-check" in parts or "__pycache__" in parts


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
            path = token[2:]
            if not _is_generated_untracked(path):
                changes.append(WorkingChange(status="?", path=path))
        elif token.startswith("u "):
            parts = token.split(" ", 10)
            changes.append(WorkingChange(status="U", path=parts[10]))
        i += 1
    return sorted(changes, key=lambda c: c.path)


def parse_staging_status(output: str) -> list[StagingChange]:
    """Parse ``git status --porcelain=v2 -z`` preserving both the index and
    worktree sides (see :class:`StagingChange`) — the read behind opt-in
    staging mode. Mirrors :func:`parse_status`'s token walk and applies the
    same generated-untracked filter, but keeps the XY pair split instead of
    collapsing it via ``_combined``."""
    tokens = output.split("\0")
    changes: list[StagingChange] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.startswith("1 "):
            parts = token.split(" ", 8)
            xy = parts[1]
            changes.append(
                StagingChange(index_status=xy[0], worktree_status=xy[1], path=parts[8])
            )
        elif token.startswith("2 "):
            parts = token.split(" ", 9)
            xy = parts[1]
            i += 1
            changes.append(
                StagingChange(
                    index_status=xy[0], worktree_status=xy[1], path=parts[9], old_path=tokens[i]
                )
            )
        elif token.startswith("? "):
            path = token[2:]
            if not _is_generated_untracked(path):
                changes.append(StagingChange(index_status=".", worktree_status="?", path=path))
        elif token.startswith("u "):
            parts = token.split(" ", 10)
            changes.append(
                StagingChange(index_status="U", worktree_status="U", path=parts[10])
            )
        i += 1
    return sorted(changes, key=lambda c: c.path)
