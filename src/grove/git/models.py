"""Core data models for git objects. No Textual imports allowed in this package."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Commit:
    sha: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: datetime
    refs: tuple[str, ...]
    subject: str

    @property
    def short_sha(self) -> str:
        return self.sha[:8]

    @property
    def is_merge(self) -> bool:
        return len(self.parents) > 1


@dataclass(frozen=True, slots=True)
class Ref:
    name: str
    """Short display name, e.g. ``bugfix/COSP-16446`` or ``origin/develop``."""
    kind: str
    """One of ``local`` | ``remote`` | ``tag``."""
    sha: str
    is_head: bool = False
    ahead: int = 0
    """Commits ahead of the upstream (local branches only)."""
    behind: int = 0
    """Commits behind the upstream (local branches only)."""
    upstream_gone: bool = False
    """The configured upstream branch no longer exists."""
    upstream: str | None = None
    """Short name of the configured upstream branch, if any."""


@dataclass(frozen=True, slots=True)
class StashEntry:
    ref: str
    """Reflog selector, e.g. ``stash@{0}``."""
    sha: str
    authored_at: datetime
    message: str
    """Full stash subject, e.g. ``WIP on main: abc123 fix thing``."""

    @property
    def branch(self) -> str | None:
        """Branch the stash was made on, parsed from the conventional subject."""
        for prefix in ("WIP on ", "On "):
            if self.message.startswith(prefix):
                rest = self.message[len(prefix):]
                return rest.split(":", 1)[0] if ":" in rest else None
        return None


@dataclass(frozen=True, slots=True)
class FileChange:
    status: str
    """Single-letter git status: A, M, D, R, C, T — plus ? for files that
    were untracked when a stash was made (Stash tab only)."""
    path: str
    old_path: str | None = None


@dataclass(frozen=True, slots=True)
class BlameLine:
    sha: str
    author: str
    authored_at: datetime

    @property
    def is_uncommitted(self) -> bool:
        return self.sha.startswith("0" * 8)


@dataclass(frozen=True, slots=True)
class WorkingChange:
    """An uncommitted change in the working tree (staged or not), relative to HEAD."""

    status: str
    """M, A, D, R, U (unmerged) or ? (untracked)."""
    path: str
    old_path: str | None = None


@dataclass(frozen=True, slots=True)
class StagingChange:
    """A working-tree change with its index (staged) and worktree (unstaged)
    sides kept separate — the read behind Grove's opt-in staging mode (Step 12).

    ``index_status`` is git's porcelain-v2 X code (the staged side) and
    ``worktree_status`` its Y code (the unstaged side); ``"."`` means unchanged
    on that side. Untracked files carry ``index_status="."`` /
    ``worktree_status="?"`` (git emits no XY pair for them), which
    ``is_untracked`` keys on; unmerged files are collapsed to ``"U"``/``"U"``
    like the combined parse. Classic mode uses the combined
    :class:`WorkingChange` instead — this split is only for placing a file in
    the Staged / Unstaged / Untracked sections."""

    index_status: str
    worktree_status: str
    path: str
    old_path: str | None = None

    @property
    def is_untracked(self) -> bool:
        return self.worktree_status == "?"

    @property
    def is_conflicted(self) -> bool:
        return "U" in (self.index_status, self.worktree_status)

    @property
    def is_staged(self) -> bool:
        """Has a staged (index-side) change — belongs in the Staged section."""
        return not self.is_untracked and self.index_status != "."

    @property
    def is_unstaged(self) -> bool:
        """Has an unstaged (worktree-side) tracked change — belongs in the
        Unstaged section. Untracked files are their own section, not counted."""
        return not self.is_untracked and self.worktree_status != "."
