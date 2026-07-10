"""Push preview: the commits about to be pushed, their files, and per-file diffs.

Modeled on ``CompareScreen`` — a JetBrains-style Outgoing view shown before a
plain ``git push``. The screen *is* the confirmation: ``p`` (or the Push
control) dismisses ``"push"`` and the caller runs the unchanged ``push``;
escape cancels (``None``). The push semantics are untouched — this only
previews what git will send, and warns (but never blocks) when the branch is
behind, since git itself refuses the resulting non-fast-forward. In exactly
that behind case (and never in "push up to here" mode, which is fast-forward
only) ``shift+f`` dismisses ``"force"``, asking the caller to start the leased
force-push flow — the same strongly-worded double confirmation the rejected
plain push offers; the force write itself stays ``force_push``, untouched.

A branch with no upstream yet gets the same preview in *publish* mode (pass a
``base`` ref — the remote's default branch): it previews the commits the branch
would introduce over that base (``<base>..HEAD``), titles itself "Publish", and
on ``p`` the caller publishes with ``--set-upstream``. Force push is never
offered in publish mode (there is no upstream to force).
"""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from grove.git.models import Commit, FileChange
from grove.git.service import GitError, GitService
from grove.widgets.compare_screen import modal_close, render_file
from grove.widgets.diff_screen import CommitDiffScreen
from grove.widgets.files_table import FilesTable
from grove.widgets.footer import GroveFooter


class OutgoingScreen(ModalScreen[str | None]):
    """Dismisses ``"push"`` to push, ``"force"`` to start the force-push
    confirmations, ``None`` (escape) to cancel."""

    BINDINGS = [
        Binding("p", "push", "Push",
                tooltip="Push these commits to the upstream (a plain push — git "
                "refuses a non-fast-forward)"),
        # A shifted letter arrives as the uppercase character key (see the
        # CLAUDE.md gotcha) — bind "F", display "shift+f".
        Binding("F", "force_push", "Force push", key_display="shift+f",
                tooltip="Force-push these commits, overwriting the upstream "
                "(safely leased, never a bare --force — asks to confirm twice)"),
        Binding("escape", "dismiss(None)", "Cancel", tooltip="Close without pushing"),
        Binding("q", "dismiss(None)", "Cancel", show=False),
    ]

    DEFAULT_CSS = """
    OutgoingScreen {
        align: center middle;
        background: $background 60%;
    }
    #outgoing-modal {
        width: 92%;
        height: 88%;
        border: round $primary;
        border-title-color: $text;
        border-subtitle-color: $text-muted;
        background: $surface;
    }
    #outgoing-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    #outgoing-warning {
        height: auto;
        padding: 0 1;
        color: $warning;
        background: $boost;
    }
    #outgoing-commits {
        width: 55%;
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    #outgoing-files-side {
        width: 45%;
        height: 1fr;
        border-left: solid $primary 30%;
    }
    #outgoing-files-header {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $boost;
    }
    #outgoing-files {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    """

    def __init__(
        self,
        git: GitService,
        branch: str,
        upstream: str,
        *,
        up_to: str | None = None,
        base: str | None = None,
    ) -> None:
        super().__init__()
        self.git = git
        self.branch = branch
        # the target ref: the existing upstream, or (publish mode) the
        # to-be-created origin/<branch> the confirm will --set-upstream to
        self.upstream = upstream
        # None → full push preview (@{u}..HEAD); a sha → "Push up to here",
        # scoping the preview and the resulting push to @{u}..<sha>.
        self.up_to = up_to
        # publish mode: the branch has no upstream, so preview the commits it
        # would introduce over the remote's default branch (<base>..HEAD) and
        # confirm a --set-upstream publish instead of a plain push.
        self.base = base
        self._publish = base is not None
        self._commits: list[Commit] = []
        self._shown_files: list[FileChange] = []
        self._current_commit: Commit | None = None
        self._loaded = False
        self._behind = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="outgoing-modal"):
            yield modal_close()
            yield Static("", id="outgoing-warning")
            with Horizontal():
                yield DataTable(cursor_type="row", id="outgoing-commits")
                with Vertical(id="outgoing-files-side"):
                    yield Static(id="outgoing-files-header")
                    yield FilesTable(cursor_type="row", show_header=False, id="outgoing-files")
            yield GroveFooter()

    def on_mount(self) -> None:
        container = self.query_one("#outgoing-modal", Vertical)
        if self._publish:
            container.border_title = f"Publish {self.branch} → {self.upstream}"
        elif self.up_to is not None:
            container.border_title = f"Push {self.branch} up to {self.up_to[:8]} → {self.upstream}"
        else:
            container.border_title = f"Push {self.branch} → {self.upstream}"
        container.border_subtitle = "Loading…"
        self.query_one("#outgoing-warning", Static).display = False
        commits = self.query_one("#outgoing-commits", DataTable)
        commits.add_column("Subject", key="subject")
        commits.add_column("Commit", key="sha")
        commits.add_column("Date", key="date")
        self.query_one("#outgoing-files", DataTable).add_column("file", key="file")
        commits.focus()
        self._load()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "push" and not self._loaded:
            return None
        # publish always has something to do (it creates the remote branch),
        # even with no commits over the base; a plain push needs commits
        if action == "push" and not self._commits and not self._publish:
            return None  # nothing outgoing yet: only cancel is offered
        if action == "force_push" and not self._force_available():
            return None
        return True

    def _force_available(self) -> bool:
        """Force push is offered in the full-push preview whenever there is
        something to push or the branch is behind — a force is most useful when
        behind (a plain push would be refused), but it is always available so
        the control is discoverable, not hidden until a push is rejected. Never
        in "push up to here" mode, which is fast-forward only (``push_up_to``
        carries no force flags), never in publish mode (there is no upstream to
        force — ``force_push`` refuses one), and never when everything is up to
        date (there is nothing to force)."""
        return bool(
            self._loaded
            and self.up_to is None
            and not self._publish
            and (self._commits or self._behind)
        )

    @work(exclusive=True)
    async def _load(self) -> None:
        tip = self.up_to or "HEAD"
        try:
            if self._publish:
                # no upstream yet: preview what publishing would introduce over
                # the remote's default branch; a new branch is never "behind"
                self._commits = await self.git.outgoing_commits(base=self.base)
                div = None
            else:
                self._commits = await self.git.outgoing_commits(tip)
                div = await self.git.divergence(tip, "@{u}")
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git push")
            return
        self._loaded = True
        behind = div[1] if div else 0
        self._behind = behind
        commits = self.query_one("#outgoing-commits", DataTable)
        for commit in self._commits:
            commits.add_row(
                commit.subject,
                commit.short_sha,
                commit.authored_at.strftime("%d.%m.%Y, %H:%M"),
                key=commit.sha,
            )
        count = len(self._commits)
        if self._publish:
            summary = f"{count} commit{'s' if count != 1 else ''} to publish"
        elif count:
            summary = f"{count} outgoing commit{'s' if count != 1 else ''}"
        else:
            summary = "Everything up to date"
        if behind:
            summary += f" · ↓{behind} behind"
        verb = "publish" if self._publish else "push"
        hint = f"p to {verb} · Esc to cancel"
        if self._force_available():
            hint = "p to push · shift+f to force push · Esc to cancel"
        self.query_one("#outgoing-modal", Vertical).border_subtitle = f"{summary} · {hint}"
        if behind:
            advice = (
                "Pull (or fetch) first, or force push (shift+f) to overwrite it."
                if self._force_available()
                else "Pull (or fetch) first."
            )
            warning = self.query_one("#outgoing-warning", Static)
            warning.update(
                Text(
                    f"⚠ {self.branch} is {behind} commit"
                    f"{'s' if behind != 1 else ''} behind {self.upstream} — "
                    "git will refuse this push as a non-fast-forward. "
                    f"{advice}",
                )
            )
            warning.display = True
        if self._commits:
            self._current_commit = self._commits[0]
            self._show_commit_files(self._commits[0])
        else:
            self.query_one("#outgoing-files-header", Static).update("No files to push")
        self.refresh_bindings()  # p gates on commits, shift+f on being behind

    def action_push(self) -> None:
        if self._loaded and self._commits:
            self.dismiss("push")

    def action_force_push(self) -> None:
        # Dismissing "force" only *asks* for a force push — the caller still
        # runs the strongly-worded double confirmation before force_push.
        if self._force_available():
            self.dismiss("force")

    # ----- files pane ------------------------------------------------------

    @work(exclusive=True, group="outgoing-files")
    async def _show_commit_files(self, commit: Commit) -> None:
        try:
            files = await self.git.commit_files(commit)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git show")
            return
        if self._current_commit is not commit:
            return  # cursor moved on while we were loading
        self._shown_files = files
        self.query_one("#outgoing-files-header", Static).update(
            f"Files in {commit.short_sha} — {len(files)}"
        )
        table = self.query_one("#outgoing-files", DataTable)
        table.clear()
        for change in files:
            table.add_row(render_file(change, self.app.current_theme), key=f"{id(change)}")
        self.refresh_bindings()  # the table's d/enter gate on rows having landed

    # ----- events ----------------------------------------------------------

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "outgoing-commits":
            return
        index = event.cursor_row
        if 0 <= index < len(self._commits):
            self._current_commit = self._commits[index]
            self._show_commit_files(self._current_commit)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "outgoing-files":
            return
        event.stop()
        index = event.cursor_row
        if not (0 <= index < len(self._shown_files)) or self._current_commit is None:
            return
        change = self._shown_files[index]
        self.app.push_screen(CommitDiffScreen(self.git, self._current_commit, change))
