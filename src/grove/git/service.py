"""Async wrapper around the git CLI.

Grove is a read-only git viewer with a small set of sanctioned mutations:
branch management (``switch_branch``, ``create_branch``, ``delete_branch``,
``delete_remote_branch``, ``rename_branch``, ``rebase_branch``,
``merge_branch``), conflict resolution
(``resolve_ours``, ``resolve_theirs``, ``mark_resolved`` — the sanctioned
index writes a conflicted state requires, each restricted to conflicted
paths — plus concluding or aborting a kept conflict via
``merge_continue``/``cherry_pick_continue``/``revert_continue``/``rebase_continue``
and ``merge_abort``/``cherry_pick_abort``/``revert_abort``/``rebase_abort``),
the stash lifecycle
(``stash_push``, ``stash_apply``, ``stash_restore_files``, ``stash_drop``),
per-file housekeeping of local changes (``track_files``, ``untrack_files``,
``ignore_files``, ``delete_files``, ``rollback_files``), committing local changes
(``commit_changes``, ``commit_hunks``), history editing on the current branch
(``cherry_pick``, ``revert_commit``, ``undo_commit``, ``amend_message``,
``amend_date``, ``squash_commits``), and remote sync of the current branch
with its upstream (``pull``, ``push``, ``push_up_to``, ``force_push``,
``fetch_prune``), plus the opt-in staging surface — Grove's one general
index-manipulation area, reachable only when staging mode is enabled
(``stage_files``, ``unstage_files``, ``stage_hunk``, ``unstage_hunk``,
``commit_staged``); with staging mode off the classic no-staging behavior is
unchanged.
Every other git
call goes through ``_run``, which rejects any subcommand not on the read-only
allowlist — so the guarantee holds no matter what the UI layer does. New
mutations must not be added to the allowlist; give them their own explicit,
documented method like the ones above so each exception stays visible and
reviewable.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from grove.git.blame import parse_blame
from grove.git.log import LOG_FORMAT, parse_log, parse_name_status
from grove.git.models import (
    BlameLine,
    Commit,
    FileChange,
    Ref,
    StagingChange,
    StashEntry,
    WorkingChange,
)
from grove.git.patch import hunk_patch
from grove.git.refs import REFS_FORMAT, parse_refs
from grove.git.stash import STASH_FORMAT, parse_stash_list
from grove.git.status import parse_staging_status, parse_status


# Grove's read-only contract: only inspection subcommands may run.
READONLY_COMMANDS = frozenset(
    {
        "log",
        "show",
        "diff",
        "diff-tree",
        "status",
        "for-each-ref",
        "branch",
        "rev-parse",
        "rev-list",
        "merge-base",
        "blame",
        "stash",
    }
)


# How many ahead/behind ``rev-list --count`` processes may run at once while
# augmenting refs with divergence badges (see ``_augment_divergence``).
DIVERGENCE_CONCURRENCY = 4


class ReadOnlyViolation(Exception):
    """Raised when something tries to run a git subcommand that could mutate the repo."""


class GitError(Exception):
    def __init__(self, args: tuple[str, ...], returncode: int, stderr: str) -> None:
        self.args_used = args
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(f"git {' '.join(args)} failed ({returncode}): {stderr.strip()}")


class ConflictError(GitError):
    """A merge-shaped operation hit a conflict.

    By default (``pending`` False) the conflicting operation is *aborted*
    before this is raised: ``merge_branch``, ``pull``, ``rebase_branch``,
    ``cherry_pick``, and ``revert_commit`` leave the repo exactly as it was
    before, never mid-sequence. This subclass carries the richer detail the
    UI needs to explain what happened instead of a bare stderr toast: the
    *operation* attempted, the branch/commit it *targeted* (empty for
    ``pull``, which takes no argument), and the *paths* that conflicted (read
    from ``status`` before the abort cleared them).

    When the caller passes ``keep_conflicts=True`` — the foundation of Grove's
    opt-in conflict resolution — the abort is *skipped* and ``pending`` is
    True: the repo is legitimately left mid-operation with the conflicted
    paths in the working tree, for the caller to resolve (``resolve_ours`` /
    ``resolve_theirs`` / ``mark_resolved``) and then conclude or abort. The
    ``keep_conflicts`` operations refuse nothing extra; the flag only changes
    whether the abort runs.
    """

    def __init__(
        self,
        args: tuple[str, ...],
        returncode: int,
        stderr: str,
        *,
        operation: str,
        target: str,
        paths: list[str],
        pending: bool = False,
    ) -> None:
        super().__init__(args, returncode, stderr)
        self.operation = operation
        self.target = target
        self.paths = paths
        self.pending = pending


class GitService:
    def __init__(self, repo_path: str | Path) -> None:
        self.repo_path = Path(repo_path)

    async def _run(self, *args: str, ok_returncodes: tuple[int, ...] = (0,)) -> str:
        if not args or args[0] not in READONLY_COMMANDS:
            raise ReadOnlyViolation(
                f"git {args[0] if args else '<none>'!s} is not on the read-only allowlist"
            )
        if args[0] == "branch" and not any(a.startswith("--contains") for a in args):
            raise ReadOnlyViolation("git branch is only allowed in --contains (listing) form")
        if args[0] == "stash" and (len(args) < 2 or args[1] != "list"):
            raise ReadOnlyViolation("git stash is only allowed in list form")
        return await self._exec(*args, ok_returncodes=ok_returncodes)

    async def _exec(
        self,
        *args: str,
        ok_returncodes: tuple[int, ...] = (0,),
        env: dict[str, str] | None = None,
    ) -> str:
        proc = await asyncio.create_subprocess_exec(
            "git",
            "-C",
            str(self.repo_path),
            *args,
            # Grove never feeds git's stdin; inheriting the TUI's would let a
            # subcommand steal keystrokes from the alternate screen
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **env} if env else None,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode not in ok_returncodes:
            raise GitError(args, proc.returncode or -1, stderr.decode(errors="replace"))
        return stdout.decode(errors="replace")

    async def switch_branch(self, branch: str, *, guess: bool = False) -> None:
        """Check out *branch* — a sanctioned mutation (see module docstring).

        Deliberately bypasses the read-only allowlist (via ``_exec``): every
        other operation stays read-only, and this one uses plain ``git switch``
        with no force flags, so git itself refuses to clobber uncommitted
        changes that would conflict.

        With *guess* (the branches tree checking out a remote branch by its
        short name, JetBrains-style) ``--guess`` lets git create a local
        branch tracking the remote one when no local branch of that name
        exists — creating a branch destroys nothing, an existing local of
        that name is simply checked out, and a name that matches several
        remotes is refused as ambiguous rather than picked. Without it,
        ``--no-guess`` pins the plain checkout to existing local branches.
        Both flags are passed explicitly so the behavior never depends on
        the user's ``checkout.guess`` config.

        ``--end-of-options`` (here and in every mutation taking a ref name
        positionally): ref names *can* be created starting with ``-`` (via
        ``git update-ref``), so a hostile clone could present a branch named
        like an option — the separator keeps such a name a ref, matching the
        discipline the read-side methods already follow.
        """
        await self._exec(
            "switch", "--guess" if guess else "--no-guess", "--end-of-options", branch
        )

    async def create_branch(self, name: str, start_point: str | None = None) -> None:
        """Create branch *name* at *start_point* (HEAD when omitted) and check
        it out (plain ``git switch --create``) — a sanctioned mutation (see
        module docstring).

        No force flags: git itself refuses an existing or invalid name, and
        refuses the checkout when uncommitted changes would conflict with
        *start_point*. Creating a branch destroys nothing, so the name prompt
        in ``BranchNameModal`` is the only confirmation.
        """
        if not name.strip():
            raise GitError(
                ("switch", "--create"), 1, "refusing to create a branch with an empty name"
            )
        args = ["switch", "--create", name]
        if start_point:
            # option-injection guard for the positional ref — see switch_branch
            args += ["--end-of-options", start_point]
        await self._exec(*args)

    async def delete_branch(self, name: str, *, force: bool = False) -> None:
        """Delete local branch *name* — a sanctioned mutation (see module
        docstring). The UI must confirm before calling it.

        Plain ``git branch --delete``: git itself refuses the checked-out
        branch and, without *force*, any branch not fully merged into HEAD.
        ``force=True`` (``-D``) discards an unmerged ref outright — like
        ``stash_drop`` git has nothing left to refuse, so the UI must confirm
        a second time before forcing (the commits stay reachable through the
        reflog until it expires).
        """
        args = ["branch", "--delete"]
        if force:
            args.append("--force")
        # option-injection guard for the positional ref — see switch_branch
        await self._exec(*args, "--end-of-options", name)

    async def delete_remote_branch(self, remote: str, branch: str) -> None:
        """Delete *branch* on *remote* (``git push <remote> --delete
        <branch>``) — a sanctioned mutation (see module docstring), and the
        one push Grove makes that isn't a plain push of the current branch:
        JetBrains-style deletion of a remote branch from the branches tree.
        Deleting on the remote affects everyone using it and cannot be undone
        from this machine (recovery depends on the server or other clones),
        and git has nothing to refuse, so the UI must confirm before calling
        it.

        Still no force flags and no general refspecs: ``--delete`` with a
        single branch name can only ever remove ``refs/heads/<branch>`` on
        the remote — it can never overwrite or publish anything. Restricted
        to branches whose remote-tracking ref ``<remote>/<branch>`` exists
        locally (validated against ``for-each-ref``), so only a branch the
        tree actually shows can be deleted, and the symbolic ``HEAD`` is
        refused outright. A successful deletion also drops the local
        remote-tracking ref; the server may still refuse on its own (e.g. a
        protected or default branch on a hosting service).
        """
        if not remote.strip() or branch.strip() in ("", "HEAD"):
            raise GitError(
                ("push", "--delete"), 1,
                f"refusing to delete remote ref {remote!r}/{branch!r}",
            )
        tracking = f"refs/remotes/{remote}/{branch}"
        known = await self._run("for-each-ref", "--format=%(refname)", tracking)
        if tracking not in {line.strip() for line in known.splitlines()}:
            raise GitError(
                ("push", "--delete"), 1,
                f"refusing to delete: no remote-tracking ref {remote}/{branch}",
            )
        # option-injection guard for the positional ref — see switch_branch
        await self._exec("push", remote, "--delete", "--end-of-options", branch)

    async def rename_branch(self, old: str, new: str) -> None:
        """Rename local branch *old* to *new* (plain ``git branch --move``) —
        a sanctioned mutation (see module docstring).

        No force flag: git itself refuses when *new* already exists or is not
        a valid branch name. A rename moves a ref label without touching
        commits, index, or working tree, so the name prompt in
        ``BranchNameModal`` is the only confirmation.
        """
        if not new.strip():
            raise GitError(
                ("branch", "--move"), 1, "refusing to rename to an empty branch name"
            )
        # option-injection guard for the positional refs — see switch_branch
        await self._exec("branch", "--move", "--end-of-options", old, new)

    async def _conflicted_paths(self) -> list[str]:
        """Paths currently in a conflicted (``U``) state — read *before* an
        abort clears them, so a conflicting merge/rebase/pull/pick/revert can
        report which files clashed. A read through ``status``; a failure here
        degrades to an empty list so the plain ``GitError`` path is used and
        the abort is never blocked."""
        with contextlib.suppress(GitError):
            return sorted(c.path for c in await self.status() if c.status == "U")
        return []

    async def _on_conflict(
        self,
        error: GitError,
        operation: str,
        target: str,
        abort_args: tuple[str, ...],
        keep_conflicts: bool,
    ) -> GitError:
        """Turn a failed merge-shaped operation into the exception to raise.

        Reads the conflicted (``U``) paths *before* touching anything. When
        those exist and *keep_conflicts* is set, the repo is left mid-operation
        and a ``ConflictError`` flagged ``pending=True`` is returned. Otherwise
        the operation is aborted (``abort_args``, under ``suppress`` so the
        abort is never blocked) and, when there were conflicts, a
        ``pending=False`` ``ConflictError`` is returned; a non-conflict failure
        returns the original *error* unchanged so the plain ``GitError`` path
        is preserved."""
        conflicted = await self._conflicted_paths()
        if conflicted and keep_conflicts:
            return ConflictError(
                error.args_used, error.returncode, error.stderr,
                operation=operation, target=target, paths=conflicted, pending=True,
            )
        with contextlib.suppress(GitError):
            await self._exec(*abort_args)
        if conflicted:
            return ConflictError(
                error.args_used, error.returncode, error.stderr,
                operation=operation, target=target, paths=conflicted, pending=False,
            )
        return error

    async def resolve_ours(self, paths: Sequence[str]) -> None:
        """Resolve conflicted *paths* by keeping *our* side (``git checkout
        --ours -- <paths>`` then ``git add -- <paths>``) — a sanctioned
        mutation (see module docstring).

        Restricted to paths currently conflicted (status ``U``, validated
        against ``status``): it is a sanctioned index write a conflicted state
        requires, and can never touch a non-conflicted path. "Ours" is the
        current branch's side of a merge/pull, or the commit being built onto
        during a cherry-pick/revert."""
        await self._resolve(paths, "--ours")

    async def resolve_theirs(self, paths: Sequence[str]) -> None:
        """Resolve conflicted *paths* by keeping *their* side (``git checkout
        --theirs -- <paths>`` then ``git add -- <paths>``) — a sanctioned
        mutation (see module docstring).

        Restricted to conflicted (``U``) paths like ``resolve_ours``. "Theirs"
        is the branch being merged/pulled in, or the commit being
        cherry-picked/reverted."""
        await self._resolve(paths, "--theirs")

    async def _resolve(self, paths: Sequence[str], side: str) -> None:
        conflicted = {c.path for c in await self.status() if c.status == "U"}
        blocked = sorted(set(paths) - conflicted)
        if blocked:
            raise GitError(
                ("checkout", side), 1,
                "refusing to resolve paths that are not conflicted: " + ", ".join(blocked),
            )
        if not paths:
            return
        await self._exec("checkout", side, "--", *paths)
        await self._exec("add", "--", *paths)

    async def mark_resolved(self, paths: Sequence[str]) -> None:
        """Mark conflicted *paths* resolved after a manual edit (``git add --
        <paths>``) — a sanctioned mutation (see module docstring).

        Restricted to paths currently conflicted (status ``U``, validated
        against ``status``), so it can only ever clear a conflict marker the
        user has edited — never stage an edit to a non-conflicted file (Grove
        still has no general staging). The user resolves the markers (in the
        Explorer editor or an outside tool); this records that resolution in
        the index so the pending operation can be concluded."""
        conflicted = {c.path for c in await self.status() if c.status == "U"}
        blocked = sorted(set(paths) - conflicted)
        if blocked:
            raise GitError(
                ("add",), 1,
                "refusing to mark-resolved paths that are not conflicted: " + ", ".join(blocked),
            )
        if not paths:
            return
        await self._exec("add", "--", *paths)

    async def merge_in_progress(self) -> bool:
        """Is a merge (or a merge-style pull) paused mid-conflict? A read
        (``git rev-parse --verify --quiet MERGE_HEAD``) used to keep the
        pending-operation banner honest."""
        return await self._ref_present("MERGE_HEAD")

    async def cherry_pick_in_progress(self) -> bool:
        """Is a cherry-pick paused mid-conflict? A read
        (``git rev-parse --verify --quiet CHERRY_PICK_HEAD``)."""
        return await self._ref_present("CHERRY_PICK_HEAD")

    async def revert_in_progress(self) -> bool:
        """Is a revert paused mid-conflict? A read
        (``git rev-parse --verify --quiet REVERT_HEAD``)."""
        return await self._ref_present("REVERT_HEAD")

    async def rebase_in_progress(self) -> bool:
        """Is a rebase paused mid-conflict? Unlike merge/cherry-pick/revert a
        stopped rebase records no ``*_HEAD`` ref — its state lives in a
        ``rebase-merge`` (or the older ``rebase-apply``) directory under the
        git dir. This resolves that directory's path with ``git rev-parse
        --git-path`` (a read on the allowlist) and checks whether it exists —
        no mutation."""
        for name in ("rebase-merge", "rebase-apply"):
            rel = (await self._run("rev-parse", "--git-path", name)).strip()
            if rel and (self.repo_path / rel).is_dir():
                return True
        return False

    async def _ref_present(self, name: str) -> bool:
        output = await self._run(
            "rev-parse", "--verify", "--quiet", name, ok_returncodes=(0, 1)
        )
        return bool(output.strip())

    async def pending_operation(self) -> str | None:
        """Which conflict-capable operation is paused mid-conflict, if any —
        ``"rebase"``, ``"cherry-pick"``, ``"revert"``, or ``"merge"`` (also a
        conflicted pull, which integrates by merge), else ``None``. Read-only
        (the ``*_in_progress`` detectors); drives the Local Changes conflict
        banner and the commit guard below. Rebase is checked first: it records
        no ``*_HEAD`` ref, so it never collides with the others."""
        if await self.rebase_in_progress():
            return "rebase"
        if await self.cherry_pick_in_progress():
            return "cherry-pick"
        if await self.revert_in_progress():
            return "revert"
        if await self.merge_in_progress():
            return "merge"
        return None

    async def _assert_no_pending_operation(self, operation: str) -> None:
        """Refuse an ordinary commit while a merge/cherry-pick/revert is paused
        mid-conflict: a plain ``git commit`` there would *conclude* that
        operation with the wrong message and parents. The kept conflict must be
        finished with ``*_continue`` or dropped with ``*_abort`` instead."""
        pending = await self.pending_operation()
        if pending is not None:
            raise GitError(
                (operation,), 1,
                f"refusing to {operation} during a pending {pending} — "
                f"finish or abort it first",
            )

    async def merge_continue(self) -> None:
        """Conclude a conflicted merge (or merge-style pull) once its conflicts
        are resolved (``git merge --continue``) — a sanctioned mutation (see
        module docstring). ``GIT_EDITOR=true`` so git never opens an editor: it
        commits the prepared merge message unchanged. git itself refuses while
        any path is still unmerged (``U``), so the UI gates the Continue control
        on zero conflicts and lets git enforce the rest."""
        await self._exec("merge", "--continue", env={"GIT_EDITOR": "true"})

    async def cherry_pick_continue(self) -> None:
        """Conclude a conflicted cherry-pick once resolved (``git cherry-pick
        --continue``) — a sanctioned mutation. ``GIT_EDITOR=true`` so no editor
        opens (the picked commit's message is reused); git refuses while any
        path is still unmerged."""
        await self._exec("cherry-pick", "--continue", env={"GIT_EDITOR": "true"})

    async def revert_continue(self) -> None:
        """Conclude a conflicted revert once resolved (``git revert
        --continue``) — a sanctioned mutation. ``GIT_EDITOR=true`` so no editor
        opens; git refuses while any path is still unmerged."""
        await self._exec("revert", "--continue", env={"GIT_EDITOR": "true"})

    async def rebase_continue(self) -> None:
        """Resume a conflicted rebase once the stopped commit's conflicts are
        resolved (``git rebase --continue``) — a sanctioned mutation.
        ``GIT_EDITOR=true`` so no editor opens (each replayed commit reuses its
        original message). git refuses while any path is still unmerged; the
        rebase then either finishes or stops again at the next conflicting
        commit in the run, leaving the repo mid-rebase for another resolve
        pass."""
        await self._exec("rebase", "--continue", env={"GIT_EDITOR": "true"})

    async def merge_abort(self) -> None:
        """Abort a pending merge/pull, restoring the exact pre-merge state
        (``git merge --abort``) — a sanctioned mutation; git can't refuse it, so
        the UI confirms first."""
        await self._exec("merge", "--abort")

    async def cherry_pick_abort(self) -> None:
        """Abort a pending cherry-pick, restoring the pre-pick state (``git
        cherry-pick --abort``) — a sanctioned mutation; the UI confirms first."""
        await self._exec("cherry-pick", "--abort")

    async def revert_abort(self) -> None:
        """Abort a pending revert, restoring the pre-revert state (``git revert
        --abort``) — a sanctioned mutation; the UI confirms first."""
        await self._exec("revert", "--abort")

    async def rebase_abort(self) -> None:
        """Abort a pending rebase, restoring the pre-rebase state (``git rebase
        --abort``) — a sanctioned mutation; the UI confirms first."""
        await self._exec("rebase", "--abort")

    async def rebase_branch(self, onto: str, *, keep_conflicts: bool = False) -> None:
        """Rebase the current branch onto *onto* (plain ``git rebase``) — a
        sanctioned mutation (see module docstring), and a history rewrite git
        has nothing to refuse, so the UI must confirm before calling it.

        Like the other history rewrites it refuses when any commit being
        rewritten (``onto..HEAD``) is already on a remote branch — Grove's
        ``push`` is a plain push with no force flags, so it could never
        reconcile the divergence. A detached HEAD is refused
        (there is no branch to move). No force flags beyond that: git itself
        refuses a dirty working tree.

        On a conflict the behavior depends on *keep_conflicts*, exactly like
        ``merge_branch``: by default (``False``) the rebase is aborted outright
        (the repo is never left mid-rebase) and a ``ConflictError`` naming the
        conflicting files is raised. With ``keep_conflicts=True`` the abort is
        skipped and the ``ConflictError`` is flagged ``pending=True`` — the repo
        is left mid-rebase for the caller to resolve, then conclude with
        ``rebase_continue`` (which may stop again at the next conflicting
        commit) or drop with ``rebase_abort``.
        """
        if (await self.current_branch()).endswith("(detached)"):
            raise GitError(("rebase",), 1, "refusing to rebase a detached HEAD")
        rewritten = (await self._run("rev-list", f"{onto}..HEAD")).split()
        local_only = set(
            (await self._run("rev-list", f"{onto}..HEAD", "--not", "--remotes")).split()
        )
        pushed = [sha[:8] for sha in rewritten if sha not in local_only]
        if pushed:
            raise GitError(
                ("rebase",), 1,
                "refusing to rebase: commits already on a remote branch would be rewritten: "
                + ", ".join(pushed),
            )
        try:
            # option-injection guard for the positional ref — see switch_branch
            await self._exec("rebase", "--end-of-options", onto)
        except GitError as error:
            raise await self._on_conflict(
                error, "rebase", onto, ("rebase", "--abort"), keep_conflicts
            ) from error

    async def merge_branch(self, branch: str, *, keep_conflicts: bool = False) -> None:
        """Merge *branch* into the current branch (plain ``git merge
        --no-edit``) — a sanctioned mutation (see module docstring). A merge
        creates history without rewriting any, but git has nothing to refuse
        for a clean merge or fast-forward, so the UI must confirm before
        calling it.

        A detached HEAD is refused (there is no branch to record the merge
        on). No force flags beyond that: git itself refuses when local
        changes would be clobbered.

        On a conflict the behavior depends on *keep_conflicts*: by default it
        is aborted outright (the repo is never left mid-merge) and raises
        ``ConflictError`` naming the conflicting files so the UI can report
        them. With ``keep_conflicts=True`` the abort is skipped and the
        ``ConflictError`` is flagged ``pending=True`` — the repo is left
        mid-merge for the caller to resolve and then conclude or abort.
        """
        if (await self.current_branch()).endswith("(detached)"):
            raise GitError(("merge",), 1, "refusing to merge onto a detached HEAD")
        try:
            # option-injection guard for the positional ref — see switch_branch
            await self._exec("merge", "--no-edit", "--end-of-options", branch)
        except GitError as error:
            raise await self._on_conflict(
                error, "merge", branch, ("merge", "--abort"), keep_conflicts
            ) from error

    async def pull(self, *, keep_conflicts: bool = False) -> str:
        """Fetch the current branch's upstream and merge it in (plain
        ``git pull --no-rebase --no-edit``) — a sanctioned mutation (see
        module docstring). Like ``merge_branch`` it creates history without
        rewriting any, but git has nothing to refuse for a clean update, so
        the UI must confirm before calling it.

        ``--no-rebase`` pins the integration to a merge regardless of
        ``pull.rebase`` config, so a conflicting pull is handled exactly like
        ``merge_branch``: by default aborted (``git merge --abort``, repo
        never left mid-merge) and raising ``ConflictError`` naming the
        conflicting files, or — with ``keep_conflicts=True`` — left mid-merge
        with a ``pending=True`` ``ConflictError`` for the caller to resolve.
        No repository or refspec arguments are ever passed, so git itself
        refuses a detached HEAD and a branch with no upstream, and refuses
        when local changes would be clobbered. Returns git's stdout so the
        caller can surface "Already up to date".
        """
        try:
            return await self._exec("pull", "--no-rebase", "--no-edit")
        except GitError as error:
            raise await self._on_conflict(
                error, "pull", "", ("merge", "--abort"), keep_conflicts
            ) from error

    async def push(self, *, set_upstream: bool = False) -> None:
        """Push the current branch to its upstream (plain ``git push``) — a
        sanctioned mutation (see module docstring). Publishing commits is
        outward-facing and git has nothing to refuse for a fast-forward
        push, so the UI must confirm before calling it.

        No force flags, ever, and no refspec arguments: git itself refuses
        a non-fast-forward push, so remote history can never be rewritten
        from Grove — which is why the history rewrites refuse commits a
        remote has already seen. ``set_upstream=True`` publishes a branch
        that has no upstream yet (``git push --set-upstream origin
        <branch>``, matching the origin fallback the branch list uses for
        divergence badges); the UI must confirm that separately. A detached
        HEAD is refused (there is no branch to push).
        """
        branch = await self.current_branch()
        if branch.endswith("(detached)"):
            raise GitError(("push",), 1, "refusing to push a detached HEAD")
        if set_upstream:
            await self._exec("push", "--set-upstream", "origin", branch)
        else:
            await self._exec("push")

    async def push_up_to(self, sha: str) -> None:
        """Push the current branch's commits up to and including *sha* to its
        upstream — JetBrains' "Push up to here" — a sanctioned mutation (see
        module docstring). Publishing commits is outward-facing, so the UI must
        confirm (via the Outgoing preview scoped to ``@{u}..<sha>``) before
        calling it.

        This is the one refspec push beyond ``delete_remote_branch``'s
        single-branch ``--delete``, and it is deliberately constrained so it can
        only ever *fast-forward* one branch:

        - **No force flags, ever.** git itself refuses a non-fast-forward,
          exactly like plain ``push``, so remote history can never be rewritten
          from Grove.
        - The push target is the fully-qualified ``refs/heads/<branch>`` of the
          branch's own upstream, resolved from ``git rev-parse --abbrev-ref
          @{u}`` (``<remote>/<branch>``), so it can only ever update that one
          branch ref — never a differently-named or additional ref.
        - *sha* must be an ancestor of HEAD (a commit already on the current
          branch's history): validated with ``merge-base`` before the push, so
          the flow can never publish a commit the current branch doesn't
          contain.

        A detached HEAD is refused (there is no branch to push) and a branch
        with no upstream is refused (this flow never publishes — plain ``push``
        owns that, behind its own confirmation)."""
        branch = await self.current_branch()
        if branch.endswith("(detached)"):
            raise GitError(("push",), 1, "refusing to push up to a commit on a detached HEAD")
        upstream = await self.upstream_of_head()
        if upstream is None:
            raise GitError(
                ("push",), 1, "refusing to push up to a commit: the branch has no upstream"
            )
        # sha must resolve to a commit and be an ancestor of HEAD — a commit on
        # the current branch's history. (merge-base(sha, HEAD) == sha ⇔ sha is
        # an ancestor of HEAD; a clean read through _run, unlike --is-ancestor
        # whose result is carried only in the exit code — deviation from the
        # plan's --is-ancestor, chosen so the check yields a clear refusal.)
        full = (
            await self._run(
                "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}", ok_returncodes=(0, 1)
            )
        ).strip()
        if not full:
            raise GitError(("push",), 1, f"unknown commit {sha}")
        base = (await self._run("merge-base", full, "HEAD")).strip()
        if base != full:
            raise GitError(
                ("push",), 1, f"{sha[:8]} is not an ancestor of HEAD — cannot push up to it"
            )
        remote, _, remote_branch = upstream.partition("/")
        await self._exec("push", remote, f"{full}:refs/heads/{remote_branch}")

    async def force_push(self) -> None:
        """Force-push the current branch to its upstream, safely leased — a
        sanctioned mutation (see module docstring) and the *only* one that ever
        passes force flags. It is offered by the UI in exactly one place: after
        a plain ``push`` was rejected as a non-fast-forward, behind a
        strongly-worded double confirmation.

        The push is always ``git push --force-with-lease --force-if-includes``
        — **never a bare ``--force``**, no repository or refspec arguments, so
        it only ever updates the current branch's own upstream:

        - ``--force-with-lease`` makes git refuse the push when the remote has
          moved past what our remote-tracking ref last saw, so a force-push can
          overwrite *only* remote commits we have already fetched and looked at
          — never commits published since our last fetch.
        - ``--force-if-includes`` additionally refuses when our remote-tracking
          ref was advanced by a background fetch whose commits our local
          history has not actually integrated, closing the lease's blind spot
          against a fetch that ran between our review and this push.

        Both guards can still be legitimately overwritten by a fetch-then-push,
        so the caller must fetch (Grove's ``fetch_prune``) and re-inspect after
        a lease refusal rather than retry blindly. A detached HEAD is refused
        (there is no branch to push) and a branch with no upstream is refused
        (there is nothing to force past — plain ``push`` publishes a new
        branch)."""
        branch = await self.current_branch()
        if branch.endswith("(detached)"):
            raise GitError(("push",), 1, "refusing to force-push a detached HEAD")
        if await self.upstream_of_head() is None:
            raise GitError(("push",), 1, "refusing to force-push: the branch has no upstream")
        await self._exec("push", "--force-with-lease", "--force-if-includes")

    async def fetch_prune(self) -> str:
        """Update remote-tracking refs and drop the ones whose upstream
        branch is gone (plain ``git fetch --prune``) — a sanctioned mutation
        (see module docstring).

        This is the most contained write Grove makes: it only ever touches
        ``refs/remotes/*``, never the working tree, index, local branches, or
        HEAD, so there is nothing git could clobber and nothing local to lose
        — ``--prune`` removes only stale remote-tracking refs, which git can
        refetch. But it does write refs and reaches the network, so like
        ``pull``/``push`` the UI must confirm before calling it.

        No repository or refspec arguments: git fetches the current branch's
        configured remote (origin by default) and prunes only that remote's
        tracking refs. Fetch works fine on a detached HEAD, so nothing is
        refused here. Git writes its progress and ``[deleted]`` lines to
        stderr, so stdout is usually empty; the caller relies on auto-refresh
        to reflect the pruned branches.

        ``GIT_TERMINAL_PROMPT=0``: this is the one mutation that also runs
        *unattended* (the auto-fetch timer), so a remote that wants
        interactive credentials must fail fast — swallowed like any other
        offline/auth error — instead of git prompting on ``/dev/tty``, which
        would hang the background worker and scribble over the TUI.
        Non-interactive credential helpers and SSH agents work as usual.
        """
        return await self._exec("fetch", "--prune", env={"GIT_TERMINAL_PROMPT": "0"})

    async def stash_push(
        self, paths: Sequence[str] | None = None, message: str | None = None
    ) -> str:
        """Stash working-tree changes — a sanctioned mutation (see module docstring).

        *paths* limits the stash to those files (``None`` stashes everything);
        untracked files are included either way. Returns git's stdout so the
        caller can surface "No local changes to save".
        """
        args = ["stash", "push", "--include-untracked"]
        if message:
            args += ["--message", message]
        if paths:
            args += ["--", *paths]
        return await self._exec(*args)

    async def stash_apply(self, entry: StashEntry, *, drop: bool = False) -> None:
        """Apply a stash to the working tree — a sanctioned mutation.

        ``drop=True`` pops instead (the stash is dropped only if the apply
        succeeds). Plain ``apply``/``pop`` with no force flags: git itself
        refuses when uncommitted changes would be overwritten.
        """
        await self._exec("stash", "pop" if drop else "apply", "--end-of-options", entry.ref)

    async def stash_restore_files(self, entry: StashEntry, paths: Sequence[str]) -> None:
        """Selective unstash: copy *paths* out of a stash into the working
        tree — a sanctioned mutation. The stash entry itself is untouched.

        ``git restore --source`` would silently clobber local edits, so this
        refuses any path that currently has uncommitted changes.
        """
        dirty = {change.path for change in await self.status()}
        blocked = sorted(set(paths) & dirty)
        if blocked:
            raise GitError(
                ("restore", "--source", entry.ref),
                1,
                "refusing to overwrite uncommitted changes: " + ", ".join(blocked),
            )
        for path in paths:
            try:
                await self._exec("restore", "--source", entry.ref, "--worktree", "--", path)
            except GitError as error:
                # Files untracked at stash time live on the stash's third parent.
                try:
                    await self._exec(
                        "restore", "--source", f"{entry.ref}^3", "--worktree", "--", path
                    )
                except GitError:
                    raise error from None

    async def track_files(self, paths: Sequence[str]) -> None:
        """Add untracked files to version control (``git add``) — a sanctioned
        mutation (see module docstring).

        Restricted to paths that are currently untracked (status ``?``), so it
        only starts tracking new files and can never stage edits to files git
        already knows about — Grove still has no general staging.
        """
        untracked = {c.path for c in await self.status() if c.status == "?"}
        blocked = sorted(set(paths) - untracked)
        if blocked:
            raise GitError(
                ("add",), 1, "refusing to add already-tracked paths: " + ", ".join(blocked)
            )
        await self._exec("add", "--", *paths)

    async def untrack_files(self, paths: Sequence[str]) -> None:
        """Remove newly-added files from version control (``git restore
        --staged``) — a sanctioned mutation (see module docstring); the inverse
        of ``track_files``.

        Restricted to paths with status ``A`` (added, not yet in HEAD), so it
        only un-does an earlier add: the files stay on disk and simply become
        untracked again.
        """
        added = {c.path for c in await self.status() if c.status == "A"}
        blocked = sorted(set(paths) - added)
        if blocked:
            raise GitError(
                ("restore", "--staged"),
                1,
                "refusing to untrack paths that are not newly added: " + ", ".join(blocked),
            )
        await self._exec("restore", "--staged", "--", *paths)

    async def ignore_files(self, paths: Sequence[str]) -> None:
        """Add untracked files to the repo's root ``.gitignore`` — a sanctioned
        mutation (see module docstring).

        Restricted to paths that are currently untracked (status ``?``), so
        tracked content is never affected. No git command runs at all: this is
        a plain append to the ``.gitignore`` file, and that edit itself shows
        up in Local Changes like any other change, where it can be reviewed
        and rolled back — that visibility and reversibility is why no UI
        confirmation is needed. Each entry is anchored to the repo root
        (leading ``/``) with glob metacharacters escaped, so it matches
        exactly the chosen file and never a same-named file elsewhere.
        """
        untracked = {c.path for c in await self.status() if c.status == "?"}
        blocked = sorted(set(paths) - untracked)
        if blocked:
            raise GitError(
                ("ignore",), 1, "refusing to ignore tracked paths: " + ", ".join(blocked)
            )
        # A .gitignore pattern is a single line, so a path containing a newline
        # (or carriage return) cannot be represented — and writing it verbatim
        # would inject extra .gitignore lines (an unintended ignore rule). Such
        # a path is unrepresentable here, so refuse it rather than corrupt the
        # file. The glob-metacharacter escaping below handles the rest.
        newline = sorted(p for p in paths if "\n" in p or "\r" in p)
        if newline:
            raise GitError(
                ("ignore",), 1,
                "refusing to ignore paths whose names contain a newline: "
                + ", ".join(repr(p) for p in newline),
            )
        gitignore = self.repo_path / ".gitignore"
        existing = gitignore.read_text() if gitignore.exists() else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        entries = "".join(
            "/" + "".join("\\" + ch if ch in "\\[]*?" else ch for ch in path) + "\n"
            for path in paths
        )
        gitignore.write_text(existing + entries)

    async def delete_files(self, paths: Sequence[str]) -> None:
        """Delete untracked files from the working tree — a sanctioned mutation
        (see module docstring), and a destructive one: like ``stash_drop``
        there is nothing git can refuse (it's a plain file removal), so the UI
        must confirm before calling it.

        Restricted to paths that are currently untracked (status ``?``), so it
        can never delete content git knows about.
        """
        untracked = {c.path for c in await self.status() if c.status == "?"}
        blocked = sorted(set(paths) - untracked)
        if blocked:
            raise GitError(
                ("delete",), 1, "refusing to delete tracked paths: " + ", ".join(blocked)
            )
        for path in paths:
            (self.repo_path / path).unlink(missing_ok=True)

    async def rollback_files(self, paths: Sequence[str]) -> None:
        """Discard uncommitted changes to tracked files, restoring them to HEAD
        (``git restore --source=HEAD --staged --worktree``) — a sanctioned
        mutation (see module docstring), and a destructive one: the changes are
        gone for good, so the UI must confirm before calling it.

        Restricted to files that exist in HEAD (statuses M/D/T and renames);
        untracked (``?``) and newly-added (``A``) files are refused — those are
        ``delete_files``/``untrack_files`` territory. Rolling back a rename
        restores the original path and removes the renamed copy.
        """
        changes = {c.path: c for c in await self.status()}
        blocked = sorted(
            p for p in paths
            if p not in changes or changes[p].status not in {"M", "D", "T", "R"}
        )
        if blocked:
            raise GitError(
                ("restore", "--source=HEAD"),
                1,
                "refusing to roll back paths without discardable changes: " + ", ".join(blocked),
            )
        for path in paths:
            change = changes[path]
            if change.status == "R" and change.old_path:
                await self._exec(
                    "restore", "--source=HEAD", "--staged", "--worktree", "--", change.old_path
                )
                await self._exec("restore", "--staged", "--", path)
                (self.repo_path / path).unlink(missing_ok=True)
            else:
                await self._exec("restore", "--source=HEAD", "--staged", "--worktree", "--", path)

    async def commit_changes(self, paths: Sequence[str], message: str) -> None:
        """Commit uncommitted changes to *paths* — a sanctioned mutation (see
        module docstring).

        Uses ``git commit --only`` with an explicit pathspec, so exactly the
        named files are committed regardless of index state — Grove still has
        no general staging area. Untracked (``?``) paths are ``git add``-ed
        first (and best-effort unstaged again if the commit then fails or the
        call is cancelled, so no staged state lingers). Every path must have a committable change in the
        current status; conflicted (``U``) paths are refused — resolve and
        commit a merge outside Grove. The message must be non-empty (git would
        otherwise try to open an editor, which a TUI can't host). Committing
        creates history but destroys nothing, so no UI confirmation is needed
        beyond the message prompt itself.
        """
        if not message.strip():
            raise GitError(("commit",), 1, "refusing to commit with an empty message")
        await self._assert_no_pending_operation("commit")
        changes = {c.path: c for c in await self.status()}
        blocked = sorted(
            p for p in paths if p not in changes or changes[p].status == "U"
        )
        if blocked:
            raise GitError(
                ("commit",),
                1,
                "refusing to commit paths without committable changes: " + ", ".join(blocked),
            )
        untracked = [p for p in paths if changes[p].status == "?"]
        pathspec: list[str] = []
        for path in paths:
            old = changes[path].old_path
            if old:
                pathspec.append(old)  # a rename commits both ends
            pathspec.append(path)
        committed = False
        try:
            if untracked:
                await self._exec("add", "--", *untracked)
            await self._exec("commit", "--only", "--message", message, "--", *pathspec)
            committed = True
        finally:
            # unstage on any exit without a commit — a GitError, but also the
            # worker being cancelled between the add and the commit; Grove has
            # no staging UI, so leaked staged state would be invisible
            if untracked and not committed:
                with contextlib.suppress(GitError):
                    await self._exec("restore", "--staged", "--", *untracked)

    async def commit_hunks(
        self,
        selections: Mapping[str, Sequence[int]],
        full_paths: Sequence[str],
        message: str,
    ) -> None:
        """Commit only selected *hunks* of some files (plus whole *full_paths*)
        as one new commit — a sanctioned mutation (see module docstring), the
        partial-commit half of committing local changes.

        *selections* maps a path to the indices of its hunks (in the current
        ``git diff HEAD`` order) to include; *full_paths* names files committed
        whole (tracked edits or untracked files with no per-hunk selection).
        Like ``commit_changes`` a non-empty message is required, every path
        must have a committable change in the current status, conflicted
        (``U``) paths are refused, and an empty overall selection is refused.
        Untracked (``?``) paths are refused *in selections* — an untracked file
        has no hunks against HEAD, so it must be committed whole via
        *full_paths*.

        Crucially, this **never opens the user's real index or working tree** —
        Grove still has no staging area. The tree is assembled in a throwaway
        index file (``GIT_INDEX_FILE`` pointing inside a temp dir, removed in a
        ``finally``): ``read-tree HEAD`` seeds it from HEAD, each selection's
        partial patch (built by :func:`grove.git.patch.hunk_patch` from a fresh
        ``git diff HEAD -- <path>``) is ``git apply --cached``-ed into it, whole
        *full_paths* are ``git add``-ed into it, then ``write-tree`` +
        ``commit-tree -p HEAD`` build the new commit. The branch ref is then
        moved with ``git reset --mixed`` (not ``--soft``): because the new tree
        differs from what the real index holds, ``--mixed`` re-points the real
        index at the new commit so nothing shows up spuriously staged — keeping
        Grove's index-equals-HEAD invariant exactly as ``undo_commit`` does —
        while leaving the working tree untouched, so the unselected hunks stay
        as the file's remaining working-tree diff. The real index is never
        *opened* during the build (all staging happens in the temp index); the
        final ``--mixed`` reset is the only real-index write, and it merely
        realigns it with the new HEAD. If the working diff changed since the UI
        captured hunk indices the
        ``apply`` fails cleanly and the error tells the user to re-select. A
        detached HEAD is allowed (``reset --mixed`` moves HEAD). Creating a
        commit destroys nothing, so the message prompt is the only confirmation.
        """
        if not message.strip():
            raise GitError(("commit-tree",), 1, "refusing to commit with an empty message")
        await self._assert_no_pending_operation("commit")
        if not selections and not full_paths:
            raise GitError(("commit-tree",), 1, "refusing to commit an empty selection")
        if any(not set(indices) for indices in selections.values()):
            raise GitError(
                ("commit-tree",), 1, "refusing to commit a file with no hunks selected"
            )
        changes = {c.path: c for c in await self.status()}
        involved = [*selections, *full_paths]
        missing = sorted(p for p in involved if p not in changes)
        if missing:
            raise GitError(
                ("commit-tree",),
                1,
                "refusing to commit paths without committable changes: " + ", ".join(missing),
            )
        conflicted = sorted(p for p in involved if changes[p].status == "U")
        if conflicted:
            raise GitError(
                ("commit-tree",), 1, "refusing to commit conflicted paths: " + ", ".join(conflicted)
            )
        untracked_selected = sorted(p for p in selections if changes[p].status == "?")
        if untracked_selected:
            raise GitError(
                ("commit-tree",),
                1,
                "refusing to select hunks of untracked files (commit them whole): "
                + ", ".join(untracked_selected),
            )
        tmpdir = Path(tempfile.mkdtemp(prefix="grove-hunk-"))
        try:
            env = {"GIT_INDEX_FILE": str(tmpdir / "index")}
            await self._exec("read-tree", "HEAD", env=env)
            patch_file = tmpdir / "patch"
            for path, indices in selections.items():
                raw = await self._run("diff", "--no-color", "HEAD", "--", path)
                try:
                    patch = hunk_patch(raw, path, set(indices))
                except ValueError as error:
                    raise GitError(("commit-tree",), 1, str(error)) from error
                patch_file.write_text(patch)
                try:
                    await self._exec("apply", "--cached", str(patch_file), env=env)
                except GitError as error:
                    raise GitError(
                        error.args_used,
                        error.returncode,
                        f"could not apply the selected hunks of {path} — the file changed, "
                        f"re-select hunks: {error.stderr}",
                    ) from error
            if full_paths:
                pathspec: list[str] = []
                for path in full_paths:
                    old = changes[path].old_path
                    if old:
                        pathspec.append(old)  # a rename stages both ends
                    pathspec.append(path)
                await self._exec("add", "--", *pathspec, env=env)
            tree = (await self._exec("write-tree", env=env)).strip()
            if tree == (await self._run("rev-parse", "HEAD^{tree}")).strip():
                raise GitError(("commit-tree",), 1, "refusing to create an empty commit")
            new_sha = (await self._exec("commit-tree", tree, "-p", "HEAD", "-m", message)).strip()
            await self._exec("reset", "--mixed", new_sha)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # --- opt-in staging mode (Step 12) ---------------------------------------
    #
    # These are Grove's one general index-manipulation surface, reachable only
    # when staging mode is enabled. In classic mode nothing calls them and the
    # "no general staging" guarantees hold verbatim. Each is an explicit,
    # sanctioned mutation that bypasses the read-only allowlist via ``_exec``,
    # validates its paths against ``status``/``staging_status``, and touches
    # only the index — never the working tree, so git has nothing to clobber
    # and the explicit stage/unstage/commit action is the confirmation.

    async def stage_files(self, paths: Sequence[str]) -> None:
        """Stage changed or untracked *paths* into the real index (``git add
        -- <paths>``) — a sanctioned mutation (see module docstring), reachable
        only in opt-in staging mode.

        Validated against ``status()``: every path must have a current change
        (any status, including untracked). This deliberately supersedes
        ``track_files``' untracked-only restriction — but only in staging mode,
        where the index *is* the user's working surface; ``track_files`` itself
        is untouched for classic mode. Staging touches only the index, never
        the working tree, so git has nothing to refuse.
        """
        changed = {c.path for c in await self.status()}
        blocked = sorted(set(paths) - changed)
        if blocked:
            raise GitError(
                ("add",), 1,
                "refusing to stage paths without a current change: " + ", ".join(blocked),
            )
        await self._exec("add", "--", *paths)

    async def unstage_files(self, paths: Sequence[str]) -> None:
        """Unstage *paths* from the real index (``git restore --staged --
        <paths>``) — a sanctioned mutation (see module docstring), reachable
        only in opt-in staging mode; the inverse of ``stage_files``.

        Validated against ``staging_status()``: every path must currently have
        a staged (index-side) change. This supersedes ``untrack_files``'
        ``A``-only restriction the same opt-in way. The files stay on disk and
        keep their worktree changes; only the index is rewound to HEAD for
        these paths.
        """
        staged = {c.path for c in await self.staging_status() if c.is_staged}
        blocked = sorted(set(paths) - staged)
        if blocked:
            raise GitError(
                ("restore", "--staged"),
                1,
                "refusing to unstage paths without a staged change: " + ", ".join(blocked),
            )
        await self._exec("restore", "--staged", "--", *paths)

    async def stage_hunk(self, path: str, hunk_indices: Sequence[int]) -> None:
        """Stage selected *hunk_indices* of *path* into the real index — a
        sanctioned mutation (see module docstring), reachable only in opt-in
        staging mode.

        The patch is sliced verbatim from the **unstaged** diff (``git diff --
        <path>`` — worktree vs index) by :func:`grove.git.patch.hunk_patch`
        and ``git apply --cached``-ed into the real index, so only those hunks
        move to the staged side; the working tree is untouched and the
        unselected hunks stay unstaged. Restricted to a tracked path with an
        unstaged change — untracked paths (no diff against the index) and
        conflicted paths (the resolution lifecycle's territory) are refused. A
        stale selection fails the apply cleanly and asks the user to re-select
        (git applies atomically, so the index is left as it was).
        """
        change = {c.path: c for c in await self.staging_status()}.get(path)
        if change is None or change.is_untracked or change.is_conflicted or not change.is_unstaged:
            raise GitError(
                ("apply", "--cached"), 1,
                f"refusing to stage hunks of {path!r}: no unstaged change to stage",
            )
        raw = await self._run("diff", "--no-color", "--", path)
        await self._apply_hunk_patch(raw, path, hunk_indices, reverse=False)

    async def unstage_hunk(self, path: str, hunk_indices: Sequence[int]) -> None:
        """Unstage selected *hunk_indices* of *path* from the real index — a
        sanctioned mutation (see module docstring), reachable only in opt-in
        staging mode; the inverse of ``stage_hunk``.

        The patch is sliced verbatim from the **staged** diff (``git diff
        --cached -- <path>`` — index vs HEAD) and ``git apply --cached
        --reverse``-ed, so only those hunks return to the unstaged side; the
        working tree is untouched. Restricted to a path with a staged change; a
        conflicted path is refused, and a stale selection fails the apply
        cleanly.
        """
        change = {c.path: c for c in await self.staging_status()}.get(path)
        if change is None or change.is_conflicted or not change.is_staged:
            raise GitError(
                ("apply", "--cached", "--reverse"), 1,
                f"refusing to unstage hunks of {path!r}: no staged change to unstage",
            )
        raw = await self._run("diff", "--no-color", "--cached", "--", path)
        await self._apply_hunk_patch(raw, path, hunk_indices, reverse=True)

    async def _apply_hunk_patch(
        self, raw: str, path: str, hunk_indices: Sequence[int], *, reverse: bool
    ) -> None:
        """Slice *hunk_indices* from *raw* (a single-file diff) via ``hunk_patch``
        and ``git apply --cached`` it into the **real** index (``--reverse`` to
        unstage). Shared by ``stage_hunk``/``unstage_hunk``. A patch that no
        longer applies (the file changed since the indices were captured)
        surfaces as a re-select ``GitError``; git applies atomically, so a
        failed apply leaves the index unchanged.
        """
        try:
            patch = hunk_patch(raw, path, set(hunk_indices))
        except ValueError as error:
            raise GitError(("apply", "--cached"), 1, str(error)) from error
        tmpdir = Path(tempfile.mkdtemp(prefix="grove-stage-"))
        try:
            patch_file = tmpdir / "patch"
            patch_file.write_text(patch)
            args = ["apply", "--cached", *(["--reverse"] if reverse else []), str(patch_file)]
            try:
                await self._exec(*args)
            except GitError as error:
                raise GitError(
                    error.args_used, error.returncode,
                    f"could not apply the selected hunks of {path} — the file changed, "
                    f"re-select hunks: {error.stderr}",
                ) from error
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def commit_staged(self, message: str) -> None:
        """Commit exactly the current index as one new commit (plain ``git
        commit --message <msg>`` — no ``--only``, no pathspec) — a sanctioned
        mutation (see module docstring), reachable only in opt-in staging mode.

        Unlike ``commit_changes``/``commit_hunks`` this commits whatever the
        user has staged into the real index (the whole point of staging mode),
        so it takes no path list. A non-empty message is required (a TUI can't
        host git's editor), an index equal to HEAD (nothing staged) is refused,
        and — like the other commit methods — it refuses while a merge / cherry-
        pick / revert / rebase is paused mid-conflict, since a plain commit
        there would conclude that operation with the wrong parents. Unstaged
        working-tree edits are left exactly as they are. Creating history
        destroys nothing, so the required message plus the explicit Commit
        press is the confirmation.
        """
        if not message.strip():
            raise GitError(("commit",), 1, "refusing to commit with an empty message")
        await self._assert_no_pending_operation("commit")
        staged = await self._run("diff", "--cached", "--name-only")
        if not staged.strip():
            raise GitError(("commit",), 1, "refusing to commit: nothing is staged")
        await self._exec("commit", "--message", message)

    async def stash_drop(self, entry: StashEntry) -> None:
        """Delete a stash entry — a sanctioned mutation (see module docstring).

        Unlike the other stash mutations, git has nothing to refuse here: the
        stashed changes are discarded outright. The UI must therefore confirm
        with the user before calling this.
        """
        await self._exec("stash", "drop", "--end-of-options", entry.ref)

    async def _assert_is_head(self, sha: str, operation: str) -> None:
        head = (await self._run("rev-parse", "HEAD")).strip()
        if sha != head:
            raise GitError(
                (operation,), 1,
                f"refusing to {operation}: {sha[:8]} is not the current HEAD commit",
            )

    async def _assert_unpushed(self, sha: str, operation: str) -> None:
        """History rewrites are restricted to commits no remote has seen —
        rewriting a pushed commit makes the branch diverge from its remote,
        and Grove's ``push`` is a plain push (no force flags), which could
        never resolve that."""
        output = await self._run(
            "branch", "--remotes", "--contains", sha, "--format=%(refname:short)"
        )
        remotes = [line.strip() for line in output.splitlines() if line.strip()]
        if remotes:
            raise GitError(
                (operation,), 1,
                f"refusing to {operation}: commit is already on remote branch "
                + ", ".join(remotes),
            )

    async def cherry_pick(self, sha: str, *, keep_conflicts: bool = False) -> None:
        """Apply commit *sha* as a new commit on the current branch
        (``git cherry-pick``) — a sanctioned mutation (see module docstring).

        Plain cherry-pick with no force flags: git itself refuses when local
        changes would be overwritten, and refuses merge commits (no ``-m`` is
        ever passed). On a conflict it is aborted outright by default (repo
        never left mid-sequence) and raises ``ConflictError`` naming the
        conflicting files; with ``keep_conflicts=True`` it is left mid-pick
        with a ``pending=True`` ``ConflictError`` for the caller to resolve.
        """
        try:
            await self._exec("cherry-pick", "--end-of-options", sha)
        except GitError as error:
            raise await self._on_conflict(
                error, "cherry-pick", sha[:8], ("cherry-pick", "--abort"), keep_conflicts
            ) from error

    async def revert_commit(self, sha: str, *, keep_conflicts: bool = False) -> None:
        """Commit the inverse of *sha* on the current branch (``git revert
        --no-edit``) — a sanctioned mutation (see module docstring).

        Creates history without rewriting any; git refuses merge commits (no
        ``-m``) and clobbering local changes. On a conflict it is aborted
        outright by default, like ``cherry_pick``, raising ``ConflictError``
        naming the conflicting files; with ``keep_conflicts=True`` it is left
        mid-revert with a ``pending=True`` ``ConflictError`` for the caller to
        resolve.
        """
        try:
            await self._exec("revert", "--no-edit", "--end-of-options", sha)
        except GitError as error:
            raise await self._on_conflict(
                error, "revert", sha[:8], ("revert", "--abort"), keep_conflicts
            ) from error

    async def undo_commit(self, sha: str) -> None:
        """Undo the last commit, returning its changes to the working tree as
        uncommitted edits (``git reset --mixed HEAD~1``) — a sanctioned
        mutation (see module docstring). A history rewrite git has nothing to
        refuse, so the UI must confirm before calling it; nothing on disk is
        lost — the commit's content stays as local changes (files it added
        become untracked again).

        Restricted to the current HEAD commit; merge commits, the root
        commit, and commits already on a remote branch are refused.
        """
        await self._assert_is_head(sha, "undo commit")
        parents = (await self._run("rev-list", "--max-count=1", "--parents", "HEAD")).split()
        if len(parents) > 2:
            raise GitError(("reset",), 1, "refusing to undo a merge commit")
        if len(parents) < 2:
            raise GitError(("reset",), 1, "refusing to undo the root commit")
        await self._assert_unpushed(sha, "undo commit")
        await self._exec("reset", "--mixed", "HEAD~1")

    async def amend_message(self, sha: str, message: str) -> None:
        """Rewrite the message of the current HEAD commit (``git commit
        --amend --only`` with no paths, which amends the message without
        sweeping in staged changes) — a sanctioned mutation (see module
        docstring). The commit's tree, parents, and author are untouched; the
        message modal itself is the confirmation.

        Restricted to the current HEAD commit; commits already on a remote
        branch and empty messages are refused.
        """
        if not message.strip():
            raise GitError(("commit",), 1, "refusing to amend with an empty message")
        await self._assert_is_head(sha, "edit message")
        await self._assert_unpushed(sha, "edit message")
        await self._exec("commit", "--amend", "--only", "--message", message)

    async def amend_date(self, sha: str, when: datetime) -> None:
        """Rewrite the author and committer timestamps of the current HEAD
        commit (``git commit --amend --only --no-edit --date`` plus
        ``GIT_COMMITTER_DATE``) — a sanctioned mutation (see module
        docstring). Tree, parents, message, and author identity are
        untouched; the date modal itself is the confirmation.

        Restricted to the current HEAD commit; commits already on a remote
        branch are refused.
        """
        await self._assert_is_head(sha, "change date")
        await self._assert_unpushed(sha, "change date")
        stamp = when.isoformat()
        await self._exec(
            "commit", "--amend", "--only", "--no-edit", f"--date={stamp}",
            env={"GIT_COMMITTER_DATE": stamp},
        )

    async def squash_commits(self, shas: Sequence[str], message: str) -> None:
        """Squash the trailing run of commits *shas* (newest first,
        ``shas[0]`` == HEAD) into a single commit — a sanctioned mutation
        (see module docstring), and a history rewrite git has nothing to
        refuse, so the UI's message prompt doubles as the confirmation.

        Implemented as ``git commit-tree HEAD^{tree}`` onto the run's base
        plus ``git reset --soft`` — the index and working tree are never
        touched (the squash commit reuses HEAD's exact tree, so local changes
        survive unchanged), and HEAD's author name/email/date are preserved.

        *shas* must be exactly the contiguous run ending at HEAD (validated
        against ``rev-list``); merge commits, the root commit, and runs
        containing a commit already on a remote branch are refused.
        """
        if len(shas) < 2:
            raise GitError(("squash",), 1, "refusing to squash fewer than two commits")
        if not message.strip():
            raise GitError(("squash",), 1, "refusing to squash with an empty message")
        output = await self._run("rev-list", f"--max-count={len(shas)}", "--parents", "HEAD")
        lines = [line.split() for line in output.splitlines()]
        if [line[0] for line in lines] != list(shas):
            raise GitError(
                ("squash",), 1,
                "refusing to squash: not the trailing run of commits ending at HEAD",
            )
        bad = [line[0][:8] for line in lines if len(line) != 2]
        if bad:
            raise GitError(
                ("squash",), 1, "refusing to squash merge or root commits: " + ", ".join(bad)
            )
        await self._assert_unpushed(shas[-1], "squash")
        author = (
            await self._run("show", "-s", "--format=%an%x00%ae%x00%aI", "HEAD")
        ).strip().split("\0")
        new_sha = (
            await self._exec(
                "commit-tree", "HEAD^{tree}", "-p", lines[-1][1], "-m", message,
                env={
                    "GIT_AUTHOR_NAME": author[0],
                    "GIT_AUTHOR_EMAIL": author[1],
                    "GIT_AUTHOR_DATE": author[2],
                },
            )
        ).strip()
        await self._exec("reset", "--soft", new_sha)

    async def log(
        self,
        ref: str = "HEAD",
        *,
        limit: int = 300,
        skip: int = 0,
        grep: str | None = None,
        author: str | None = None,
        pickaxe: str | None = None,
    ) -> list[Commit]:
        args = [
            "log",
            "--topo-order",
            "-z",
            f"--format={LOG_FORMAT}",
            f"--max-count={limit}",
            f"--skip={skip}",
        ]
        if grep:
            args += [f"--grep={grep}", "--regexp-ignore-case", "--fixed-strings"]
        if author:
            args += [f"--author={author}", "--regexp-ignore-case"]
        if pickaxe:
            args.append(f"-S{pickaxe}")  # commits that add/remove this string
        # --end-of-options: *ref* is a ref name that may come from a cloned
        # repo, and git ref names can begin with "-" (git update-ref allows
        # what git branch refuses). Without this guard a branch literally named
        # "--output=<path>" would be parsed by git log as its file-writing
        # option, not as a revision — an arbitrary-file-write. The trailing
        # "--" only stops pathspec parsing, not option parsing, so it is not
        # enough on its own. See test_log_refuses_option_like_ref_name.
        output = await self._run(*args, "--end-of-options", ref, "--")
        return parse_log(output)

    async def upstream_of_head(self) -> str | None:
        """Upstream tracking ref of the current branch (e.g. ``origin/main``),
        or ``None`` when the branch has no upstream configured or HEAD is
        detached. A pure read (``git rev-parse --abbrev-ref
        --symbolic-full-name @{u}``) — used to decide whether the push preview
        can be shown; ``push`` itself still owns publishing an upstream-less
        branch."""
        try:
            output = await self._run(
                "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"
            )
        except GitError:
            return None
        return output.strip() or None

    async def default_remote_branch(self, remote: str = "origin") -> str | None:
        """The remote's default branch (e.g. ``origin/main``), resolved from the
        ``refs/remotes/<remote>/HEAD`` symref via ``git rev-parse --abbrev-ref``.
        ``None`` when it isn't set — that symref is created by ``git clone`` and
        ``git remote set-head``, but not by a bare ``git remote add``. Used as
        the base for the push preview when a branch has no upstream yet: the
        commits it would publish are those in ``<default>..HEAD``. Read-only."""
        try:
            out = (await self._run("rev-parse", "--abbrev-ref", f"{remote}/HEAD")).strip()
        except GitError:
            return None
        # when the symref is unset git may still echo the literal "<remote>/HEAD"
        return None if not out or out.endswith("/HEAD") else out

    async def outgoing_commits(
        self, tip: str = "HEAD", *, base: str | None = None
    ) -> list[Commit]:
        """Commits on the current branch not yet on its upstream
        (``@{u}..<tip>``), newest first — the push preview. A pure read reusing
        ``log``; empty when there is no upstream or nothing is outgoing. *tip*
        defaults to ``HEAD`` (a full push preview); "Push up to here" passes the
        selected commit's sha to preview only the commits up to and including
        it (``@{u}..<sha>``). When *base* is given (the publish preview for a
        branch with no upstream), the range is ``<base>..<tip>`` instead — the
        commits the branch would introduce over the remote's default branch —
        and the upstream check is skipped, since there is none yet."""
        if base is not None:
            return await self.log(f"{base}..{tip}", limit=500)
        if await self.upstream_of_head() is None:
            return []
        return await self.log(f"@{{u}}..{tip}", limit=500)

    async def divergence(
        self, local: str = "HEAD", remote: str = "@{u}"
    ) -> tuple[int, int] | None:
        """Public ahead/behind of *local* vs *remote* (``rev-list
        --left-right --count``); ``None`` when either ref can't be resolved
        (no upstream, detached HEAD). Read-only."""
        try:
            return await self._divergence(local, remote)
        except GitError:
            return None

    async def diff_range_files(self, base: str, target: str) -> list[FileChange]:
        """Files that differ between merge-base(base, target) and target — PR semantics."""
        # --end-of-options: base/target are ref names (possibly from a cloned
        # repo), and git diff honors a file-writing --output option. A ref
        # named "--output=<path>" would otherwise write an arbitrary file. See
        # the log() note above.
        output = await self._run(
            "diff", "--no-color", "-M", "-z", "--name-status",
            "--end-of-options", f"{base}...{target}",
        )
        return parse_name_status(output)

    async def diff_range(self, base: str, target: str, path: str) -> str:
        return await self._run(
            "diff", "--no-color", "-M", "--end-of-options", f"{base}...{target}", "--", path
        )

    async def blame(self, path: str, rev: str | None = None) -> dict[int, BlameLine]:
        """Per-line last-touching commit; *rev* = None blames the working tree copy."""
        args = ["blame", "--line-porcelain"]
        if rev:
            args.append(rev)
        args += ["--", path]
        return parse_blame(await self._run(*args))

    async def stashes(self) -> list[StashEntry]:
        output = await self._run("stash", "list", "-z", f"--format={STASH_FORMAT}")
        return parse_stash_list(output)

    async def stash_files(self, entry: StashEntry) -> list[FileChange]:
        output = await self._run(
            "diff", "--no-color", "-M", "-z", "--name-status", f"{entry.ref}^", entry.ref
        )
        files = parse_name_status(output) + await self._stash_untracked_files(entry)
        return sorted(files, key=lambda change: change.path)

    async def _stash_untracked_files(self, entry: StashEntry) -> list[FileChange]:
        """Files untracked at stash time, recorded by ``stash push -u`` on a
        third parent commit. Reported with status ``?`` like the working tree."""
        try:
            sha = (await self._run("rev-parse", f"{entry.ref}^3")).strip()
        except GitError:
            return []  # stash was made without untracked files
        output = await self._run("diff-tree", "-r", "-z", "--name-status", "--root", sha)
        return [
            replace(change, status="?")
            for change in parse_name_status(output, skip_sha=sha)
        ]

    async def fingerprint(self) -> tuple[str, str]:
        """Cheap change detectors: (repo state: HEAD+refs, worktree state: status+stashes).

        Used by auto-refresh to decide whether anything needs reloading.
        """
        repo_state, worktree_state, _, _ = await self.fingerprint_counts()
        return repo_state, worktree_state

    async def fingerprint_counts(self) -> tuple[str, str, int, int]:
        """Like :meth:`fingerprint`, but also returns the dirty-file count and
        the stash count, parsed from the very same ``status``/``stash list``
        output the fingerprint already fetches — so the tab-label badges cost
        no extra git process. Dirty count uses :func:`parse_status` (matching
        exactly what the Local Changes list shows, generated-file filtering
        included); stash count is one line per stashed changeset."""
        refs = await self._run(
            "for-each-ref", f"--format={REFS_FORMAT}", "refs/heads", "refs/remotes", "refs/tags"
        )
        try:
            head = await self._run("rev-parse", "HEAD")
        except GitError:
            head = ""  # repo without commits yet
        status = await self._run("status", "--porcelain=v2", "-z", "--untracked-files=all")
        stashes = await self._run("stash", "list", "--format=%H")
        return head + refs, status + stashes, len(parse_status(status)), len(stashes.split())

    async def file_history(self, path: str, *, limit: int = 500) -> list[Commit]:
        output = await self._run(
            "log",
            "--follow",
            "-z",
            f"--format={LOG_FORMAT}",
            f"--max-count={limit}",
            "HEAD",
            "--",
            path,
        )
        return parse_log(output)

    async def status(self) -> list[WorkingChange]:
        output = await self._run("status", "--porcelain=v2", "-z", "--untracked-files=all")
        return parse_status(output)

    async def staging_status(self) -> list[StagingChange]:
        """Working-tree changes with their index (staged) and worktree
        (unstaged) sides kept separate (see :class:`StagingChange`) — the read
        behind opt-in staging mode. Classic mode uses the combined ``status()``
        instead. Read-only."""
        output = await self._run("status", "--porcelain=v2", "-z", "--untracked-files=all")
        return parse_staging_status(output)

    async def diff_file(self, change: WorkingChange) -> str:
        """Unified diff of one working-tree file vs HEAD (JetBrains Local Changes semantics)."""
        if change.status == "?":
            # --no-index exits 1 when the files differ, which is the expected case
            return await self._run(
                "diff", "--no-color", "--no-index", "--", "/dev/null", change.path,
                ok_returncodes=(0, 1),
            )
        paths = [p for p in (change.old_path, change.path) if p]
        return await self._run("diff", "--no-color", "-M", "HEAD", "--", *paths)

    async def staging_diff(
        self, path: str, *, staged: bool, untracked: bool = False, old_path: str | None = None
    ) -> str:
        """Unified diff of one file's *staged* or *unstaged* side — the read
        behind opt-in staging mode's per-section diff (Step 12). Read-only.

        With ``staged=True`` it is the index vs HEAD (``git diff --cached``),
        matching the Staged section; with ``staged=False`` the worktree vs the
        index (``git diff``), matching the Unstaged section. An ``untracked``
        file has no index entry, so it diffs against ``/dev/null`` like
        ``diff_file`` does (its only side is unstaged)."""
        if untracked:
            return await self._run(
                "diff", "--no-color", "--no-index", "--", "/dev/null", path,
                ok_returncodes=(0, 1),
            )
        paths = [p for p in (old_path, path) if p]
        if staged:
            return await self._run("diff", "--no-color", "-M", "--cached", "HEAD", "--", *paths)
        return await self._run("diff", "--no-color", "-M", "--", *paths)

    async def has_staged_changes(self) -> bool:
        """Whether the index differs from HEAD (something is staged) — a
        read-only check used by classic mode to warn, once, that Grove reads
        status as combined and will fold any pre-staged content into a commit."""
        return bool((await self._run("diff", "--cached", "--name-only")).strip())

    async def working_line_diff(self, path: str) -> str:
        """Zero-context unified diff of one working-tree file vs HEAD — the
        hunk headers alone locate every changed line (see ``linediff.py``),
        feeding the Explorer editor's change-marker gutter. Read-only; an
        untracked file simply produces an empty diff."""
        return await self._run("diff", "--no-color", "-U0", "HEAD", "--", path)

    async def commit_file_diff(self, commit: Commit, change: FileChange) -> str:
        """Unified diff of one file as changed by a commit (vs first parent)."""
        paths = [p for p in (change.old_path, change.path) if p]
        if commit.parents:
            return await self._run(
                "diff", "--no-color", "-M", commit.parents[0], commit.sha, "--", *paths
            )
        return await self._run(
            "diff-tree", "-p", "--root", "--no-color", commit.sha, "--", *paths
        )

    async def commit_diff(self, commit: Commit) -> str:
        """Whole-commit unified diff vs its first parent (or the root for an initial
        commit). Read-only — the AI layer uses this to summarize a commit."""
        if commit.parents:
            return await self._run(
                "diff", "--no-color", "-M", commit.parents[0], commit.sha
            )
        return await self._run("diff-tree", "-p", "--root", "--no-color", commit.sha)

    async def stash_diff(self, entry: StashEntry) -> str:
        """Whole-stash unified diff vs the commit it was stashed on, plus the files
        untracked at stash time (they live on the stash's third parent, outside the
        ``ref^..ref`` range). Read-only — the AI layer uses this to summarize a stash."""
        diff = await self._run("diff", "--no-color", "-M", f"{entry.ref}^", entry.ref)
        try:
            sha = (await self._run("rev-parse", f"{entry.ref}^3")).strip()
        except GitError:
            return diff  # stash was made without untracked files
        untracked = await self._run("diff-tree", "-p", "--root", "--no-color", sha)
        return "\n".join(part for part in (diff, untracked) if part.strip())

    async def combined_working_diff(self, changes: list[WorkingChange]) -> str:
        """Concatenated working-tree diff over a set of changes (reusing ``diff_file``'s
        per-change semantics, including the ``--no-index`` path for untracked files).
        Read-only — the AI layer uses this to draft a commit message or summary."""
        parts: list[str] = []
        for change in changes:
            text = await self.diff_file(change)
            if text.strip():
                parts.append(text)
        return "\n".join(parts)

    async def branches_containing(self, sha: str) -> list[str]:
        output = await self._run(
            "branch", "-a", "--contains", sha, "--format=%(refname:short)"
        )
        return [
            line for line in output.splitlines() if line.strip() and not line.endswith("/HEAD")
        ]

    async def repo_root(self) -> Path:
        """The work tree's top-level directory (``git rev-parse
        --show-toplevel``). Its name is the project name shown in the status
        strip; resolving the top level means Grove launched from a subdirectory
        still names the project after its root, not the subdirectory. Falls back
        to ``repo_path`` when git can't answer (e.g. a bare or absent repo)."""
        try:
            out = (await self._run("rev-parse", "--show-toplevel")).strip()
        except GitError:
            return self.repo_path
        return Path(out) if out else self.repo_path

    async def current_branch(self) -> str:
        """Name of the checked-out branch, or ``"<sha> (detached)"`` on a detached HEAD."""
        try:
            name = (await self._run("rev-parse", "--abbrev-ref", "HEAD")).strip()
        except GitError:
            # unborn branch (repo without commits): rev-parse can't resolve
            # HEAD, but the status header still names the branch
            output = await self._run("status", "--porcelain=v2", "--branch", "-z")
            for record in output.split("\0"):
                if record.startswith("# branch.head "):
                    return record.removeprefix("# branch.head ")
            return ""
        if name != "HEAD":
            return name
        sha = (await self._run("rev-parse", "--short", "HEAD")).strip()
        return f"{sha} (detached)"

    async def refs(self) -> list[Ref]:
        output = await self._run(
            "for-each-ref",
            f"--format={REFS_FORMAT}",
            "refs/heads",
            "refs/remotes",
            "refs/tags",
        )
        refs = parse_refs(output)
        return await self._augment_divergence(refs)

    async def _augment_divergence(self, refs: list[Ref]) -> list[Ref]:
        """For local branches with no configured upstream, fall back to the
        same-named origin branch for ahead/behind counts (JetBrains behavior)."""
        remote_names = {r.name for r in refs if r.kind == "remote"}
        pending = [
            (index, ref)
            for index, ref in enumerate(refs)
            if ref.kind == "local"
            and ref.upstream is None
            and f"origin/{ref.name}" in remote_names
        ]
        if not pending:
            return refs
        # bound the fan-out: a branch-heavy repo would otherwise spawn one git
        # process per upstream-less branch all at once on every refs reload
        semaphore = asyncio.Semaphore(DIVERGENCE_CONCURRENCY)

        async def bounded(local: str, remote: str) -> tuple[int, int]:
            async with semaphore:
                return await self._divergence(local, remote)

        counts = await asyncio.gather(
            *(bounded(ref.name, f"origin/{ref.name}") for _, ref in pending),
            return_exceptions=True,
        )
        for (index, ref), result in zip(pending, counts):
            if isinstance(result, tuple):
                refs[index] = replace(ref, ahead=result[0], behind=result[1])
        return refs

    async def _divergence(self, local: str, remote: str) -> tuple[int, int]:
        # --end-of-options: local/remote are ref names (see the log() note);
        # guard against a ref name that begins with "-" being parsed as an
        # option rather than a revision.
        output = await self._run(
            "rev-list", "--left-right", "--count", "--end-of-options", f"{local}...{remote}"
        )
        ahead, behind = output.split()
        return int(ahead), int(behind)

    async def ref_exists(self, ref: str) -> bool:
        """Does *ref* still resolve to a commit? Used by the log pane to drop
        a stale branch filter after the branch is renamed or deleted."""
        # --end-of-options: *ref* is a ref name (see the log() note); without
        # it a ref beginning with "-" would be parsed as a rev-parse option.
        output = await self._run(
            "rev-parse", "--verify", "--quiet", "--end-of-options",
            f"{ref}^{{commit}}", ok_returncodes=(0, 1),
        )
        return bool(output.strip())

    async def commit_message(self, sha: str) -> str:
        return (await self._run("show", "-s", "--format=%B", sha)).strip()

    async def commit_messages(self, shas: Sequence[str]) -> list[str]:
        """Full messages of *shas*, in the given order, in one git call
        (``--no-walk=unsorted`` reads exactly the listed commits without
        reordering them)."""
        if not shas:
            return []
        output = await self._run("log", "--no-walk=unsorted", "--format=%B%x00", *shas)
        return [part.strip() for part in output.split("\0")[:-1]]

    async def commit_files(self, commit: Commit) -> list[FileChange]:
        if commit.parents:
            # Merge commits are diffed against the first parent, like JetBrains does.
            output = await self._run(
                "diff-tree", "-r", "-M", "-z", "--name-status", commit.parents[0], commit.sha
            )
            return parse_name_status(output)
        output = await self._run(
            "diff-tree", "-r", "-M", "-z", "--name-status", "--root", commit.sha
        )
        return parse_name_status(output, skip_sha=commit.sha)
