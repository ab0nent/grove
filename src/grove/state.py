"""Per-repo local state for Grove — currently the JetBrains-style changelists.

Changelists are named work buckets over the Local Changes mark model
(``feature``, ``cleanup``, ``wip``, …). They are **pure Grove state**: assigning
a file to a bucket never runs a single git command, so the read-only contract in
``CLAUDE.md`` is untouched. Marks stay the commit mechanism; a changelist only
groups the file list and lets ``space`` on a header mark a whole bucket at once.

This is a pure module — no Textual imports — so it can be loaded before the app
starts and unit-tested in isolation, exactly like :mod:`grove.config`. State
lives in a small per-repo JSON file under the XDG config directory, keyed by a
sha1 of the resolved repo path, so Grove never writes inside the repo or
``.git``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

# The default (and initially only) changelist, always present and active until
# the user creates another — matching JetBrains' default "Changes" node.
DEFAULT_CHANGELIST = "Changes"


def state_dir() -> Path:
    """Directory holding the per-repo state files:
    ``$XDG_CONFIG_HOME/grove/state/`` (falling back to ``~/.config`` when the env
    var is unset) — a sibling of ``config.json``, never inside the repo."""
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "grove" / "state"


def state_path(repo_path: Path) -> Path:
    """The state file for a repo: ``<state_dir>/<sha1-of-resolved-path>.json``."""
    key = hashlib.sha1(str(Path(repo_path).resolve()).encode()).hexdigest()
    return state_dir() / f"{key}.json"


@dataclass
class GroveState:
    """Local, per-repo state. ``changelists`` maps a bucket name to the paths
    explicitly assigned to it (insertion order preserved for display);
    ``active_changelist`` is the bucket unassigned changed files fall into and
    the one a new file lands in. There is always at least one changelist and the
    active one always exists."""

    changelists: dict[str, list[str]] = field(
        default_factory=lambda: {DEFAULT_CHANGELIST: []}
    )
    active_changelist: str = DEFAULT_CHANGELIST
    # Optional pre-commit check commands (Step 8), run in the repo root before a
    # commit lands. These are the *user's own* shell commands — edited directly
    # in this JSON file, run like the Terminal tab's shell, never through
    # ``GitService``. Empty (the default) means no checks and zero effect.
    commit_checks: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, repo_path: Path) -> GroveState:
        """Read the repo's state file, tolerating a missing file or malformed
        JSON by returning defaults. Unknown keys are ignored and the content is
        normalized so the invariants above always hold."""
        try:
            raw = json.loads(state_path(repo_path).read_text())
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)}
        state = cls(**{k: v for k, v in raw.items() if k in known})
        state._normalize()
        return state

    def save(self, repo_path: Path) -> None:
        path = state_path(repo_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "changelists": self.changelists,
                    "active_changelist": self.active_changelist,
                    "commit_checks": self.commit_checks,
                },
                indent=2,
            )
            + "\n"
        )

    # ---- invariants ----------------------------------------------------------

    def _normalize(self) -> None:
        """Coerce loaded content into the invariants: a non-empty dict of
        ``str -> list[str]``, each path in at most one bucket, and an
        ``active_changelist`` that exists."""
        clean: dict[str, list[str]] = {}
        seen: set[str] = set()
        if isinstance(self.changelists, dict):
            for name, paths in self.changelists.items():
                if not isinstance(name, str):
                    continue
                bucket: list[str] = []
                if isinstance(paths, list):
                    for path in paths:
                        if isinstance(path, str) and path not in seen:
                            seen.add(path)
                            bucket.append(path)
                clean[name] = bucket
        if not clean:
            clean = {DEFAULT_CHANGELIST: []}
        self.changelists = clean
        if self.active_changelist not in self.changelists:
            self.active_changelist = next(iter(self.changelists))
        # commit_checks must be a list of non-empty strings
        if isinstance(self.commit_checks, list):
            self.commit_checks = [c for c in self.commit_checks if isinstance(c, str) and c.strip()]
        else:
            self.commit_checks = []

    # ---- queries -------------------------------------------------------------

    def list_of(self, path: str) -> str:
        """The bucket a path is explicitly assigned to, else the active one."""
        for name, paths in self.changelists.items():
            if path in paths:
                return name
        return self.active_changelist

    def grouped(self, paths: list[str]) -> list[tuple[str, list[str]]]:
        """Group the given (currently-changed) paths by bucket, in changelist
        order; each path keeps its position from *paths*. Unassigned paths fall
        into the active bucket."""
        buckets: dict[str, list[str]] = {name: [] for name in self.changelists}
        for path in paths:
            buckets[self.list_of(path)].append(path)
        return [(name, buckets[name]) for name in self.changelists]

    # ---- mutations (each returns True when it changed something) -------------

    def create(self, name: str) -> bool:
        name = name.strip()
        if not name or name in self.changelists:
            return False
        self.changelists[name] = []
        return True

    def rename(self, old: str, new: str) -> bool:
        new = new.strip()
        if old not in self.changelists or not new or new in self.changelists:
            return False
        # rebuild to preserve insertion order with the key renamed in place
        self.changelists = {
            (new if name == old else name): paths
            for name, paths in self.changelists.items()
        }
        if self.active_changelist == old:
            self.active_changelist = new
        return True

    def delete(self, name: str) -> bool:
        """Remove a bucket; its files fall back to the active bucket (they
        become unassigned). Deleting the active one moves active to another;
        deleting the last one recreates the default."""
        if name not in self.changelists:
            return False
        del self.changelists[name]
        if not self.changelists:
            self.changelists = {DEFAULT_CHANGELIST: []}
        if self.active_changelist not in self.changelists:
            self.active_changelist = next(iter(self.changelists))
        return True

    def set_active(self, name: str) -> bool:
        if name not in self.changelists or name == self.active_changelist:
            return False
        self.active_changelist = name
        return True

    def pin_all(self, paths: list[str]) -> bool:
        """Give every currently-unassigned path an explicit spot in the active
        bucket. Called right before the active bucket changes, so existing files
        stay where they are shown instead of all sweeping into the new active
        bucket — only *newly-appearing* changes follow the active bucket."""
        assigned = {p for bucket in self.changelists.values() for p in bucket}
        changed = False
        for path in paths:
            if path not in assigned:
                self.changelists[self.active_changelist].append(path)
                assigned.add(path)
                changed = True
        return changed

    def assign(self, path: str, name: str) -> bool:
        """Move a path into a bucket. Assigning to the active bucket clears the
        explicit assignment (unassigned files already show under active)."""
        current = self.list_of(path)
        if name not in self.changelists or current == name:
            return False
        for paths in self.changelists.values():
            if path in paths:
                paths.remove(path)
        if name != self.active_changelist:
            self.changelists[name].append(path)
        return True

    def prune(self, valid_paths: set[str]) -> bool:
        """Drop any assigned path no longer in the working tree — a file that
        left ``status()`` keeps no stale bucket membership."""
        changed = False
        for paths in self.changelists.values():
            kept = [p for p in paths if p in valid_paths]
            if len(kept) != len(paths):
                paths[:] = kept
                changed = True
        return changed
