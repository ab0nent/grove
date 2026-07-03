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


@dataclass(frozen=True, slots=True)
class FileChange:
    status: str
    """Single-letter git status: A, M, D, R, C, T."""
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
