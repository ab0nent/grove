"""Right pane of Local Changes: diff viewer for the selected file (unified or split)."""

from __future__ import annotations

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.theme import Theme
from textual.widgets import RichLog

from grove.git.diff import FileDiff, parse_diff
from grove.git.models import BlameLine, WorkingChange
from grove.git.service import GitError, GitService
from grove.ui import theme
from grove.widgets.diff_render import HUNK_NAV_BINDINGS, DiffRenderer, HunkNavigation


class DiffPanel(HunkNavigation, Vertical):
    BINDINGS = [
        *HUNK_NAV_BINDINGS,
        Binding("space", "mark_hunk", "Mark hunk",
                tooltip="Mark the hunk under the top of the view for a partial commit — "
                "or, in staging mode, stage/unstage it in the index immediately"),
    ]

    class HunkSelectionChanged(Message):
        """The user toggled a hunk mark; carries the file's full mark set and
        its current hunk count so the file list can show ●/◐ and the commit can
        route whole vs partial files. Classic mode only — staging mode posts
        HunkStageRequested instead."""

        def __init__(self, path: str, marked: set[int], total: int) -> None:
            self.path = path
            self.marked = marked
            self.total = total
            super().__init__()

    class HunkStageRequested(Message):
        """Staging mode: the user pressed space on the current hunk to move it
        across the index — staged (viewing the unstaged side) or unstaged
        (viewing the staged side). Carries the path, the hunk index, and which
        side was shown, so the file list runs the right stage_hunk/unstage_hunk."""

        def __init__(self, path: str, index: int, staged: bool | None) -> None:
            self.path = path
            self.index = index
            self.staged = staged
            super().__init__()

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self.current_diff: FileDiff | None = None
        self._change: WorkingChange | None = None
        self.mode = "unified"
        self.annotate = False
        self._blame: dict[int, BlameLine] | None = None
        self._resize_timer = None
        # hunk indices marked for a partial commit of the shown file; the
        # authoritative copy lives in ChangesListPanel, this mirrors it for
        # rendering and toggling
        self._marked: set[int] = set()
        # the shown file's commit intent, applied to _marked once its diff loads
        self._pending_selected = False
        self._pending_partial: set[int] | None = None
        # in opt-in staging mode, which side of the file to diff: True = staged
        # (index vs HEAD), False = unstaged (worktree vs index), None = classic
        # combined diff (worktree vs HEAD)
        self._staged: bool | None = None

    def compose(self) -> ComposeResult:
        yield RichLog(highlight=False, markup=False, auto_scroll=False, wrap=False)

    def on_mount(self) -> None:
        self.border_title = "Diff"
        self.app.theme_changed_signal.subscribe(self, self._on_theme_changed)

    def _on_theme_changed(self, theme: Theme) -> None:
        self.refresh_theme(dark=theme.dark)

    def set_branch(self, branch: str) -> None:
        """Show the checked-out branch in the bottom-right corner."""
        self.border_subtitle = f"on {branch}" if branch else ""

    def action_toggle_layout(self) -> None:
        self.mode = "split" if self.mode == "unified" else "unified"
        if self.current_diff is not None:
            self._render_diff(self.current_diff)

    def action_toggle_annotations(self) -> None:
        self.annotate = not self.annotate
        if self.current_diff is None:
            return
        if self.annotate and self._blame is None and self._change is not None:
            self._load_blame(self._change)
        else:
            self._render_diff(self.current_diff)

    def refresh_theme(self, *, dark: bool | None = None) -> None:
        if self.current_diff is not None:
            self._render_diff(self.current_diff, dark=dark)
        elif self._change is None:
            self.show_empty()

    @work(exclusive=True, group="blame")
    async def _load_blame(self, change: WorkingChange) -> None:
        try:
            self._blame = await self.git.blame(change.path)
        except GitError as error:
            self.annotate = False
            self.notify(error.stderr.strip() or str(error), severity="error", title="git blame")
            return
        if self.current_diff is not None:
            self._render_diff(self.current_diff)

    def show_change(
        self,
        change: WorkingChange,
        *,
        selected: bool = False,
        partial: set[int] | None = None,
        staged: bool | None = None,
    ) -> None:
        """Load a file's diff. *selected* / *partial* carry its commit intent
        (whole-file marked, or a specific partial hunk set), applied to the hunk
        marks once the diff — and thus the hunk count — is known. *staged*
        selects which side to diff in staging mode (True staged, False unstaged,
        None the classic combined diff)."""
        self._pending_selected = selected
        self._pending_partial = partial
        self._staged = staged
        self._load(change)

    def action_mark_hunk(self) -> None:
        if self.current_diff is None or self._change is None or not self._hunk_offsets:
            return
        # reconcile the hunk cursor with the scroll (respects a manual scroll),
        # then act on it — it is what the highlight will show
        index = self._resolve_current_hunk()
        self._active_hunk = index
        if self.app.config.staging_mode:
            # staging mode: stage the current hunk (viewing the unstaged side)
            # or unstage it (the staged side) immediately — no deferred marks;
            # the file list runs the mutation and refreshes the split
            self.post_message(self.HunkStageRequested(self._change.path, index, self._staged))
            return
        if index in self._marked:
            self._marked.discard(index)
        else:
            self._marked.add(index)
        self._rerender_keeping_scroll()
        # the file list owns the authoritative marks and decides ●/◐ inclusion
        self.post_message(
            self.HunkSelectionChanged(
                self._change.path, set(self._marked), len(self.current_diff.hunks)
            )
        )

    def _on_active_hunk_changed(self) -> None:
        # n/p moved the hunk cursor — re-render so the highlight follows it
        # (and the "hunk i/n" title cue), keeping the reader's scroll position
        self._rerender_keeping_scroll()

    def _rerender_keeping_scroll(self) -> None:
        """Re-render the current diff (to move the active-hunk highlight or a
        mark) without losing the reader's place — ``_render_diff`` scrolls home,
        so we capture and restore the scroll around it."""
        if self.current_diff is None:
            return
        log = self.query_one(RichLog)
        y = round(log.scroll_y)
        self._render_diff(self.current_diff)
        log.scroll_to(y=y, animate=False)
        self._update_title()  # re-resolve the hunk cue against the restored scroll

    def _update_title(self) -> None:
        if self._change is None or self.current_diff is None:
            self.border_title = "Diff"
            return
        added, removed = self.current_diff.stats
        title = f"{self._change.path}  [+{added} −{removed}]"
        total = len(self.current_diff.hunks)
        if total > 1 and self._hunk_offsets:
            title += f"  · hunk {self._resolve_current_hunk() + 1}/{total}"
        self.border_title = title

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "mark_hunk":
            # only hunk-markable diffs: a tracked, non-conflicted, non-binary
            # file with hunks (an untracked file has no hunks against HEAD — it
            # commits/stages whole from the file list). The same gate serves
            # both modes: classic space marks the hunk for a partial commit,
            # staging-mode space stages/unstages it in the index (Step 12c).
            if not self._hunk_offsets or self._change is None:
                return None
            if self._change.status in ("?", "U"):
                return None
            if self.current_diff is None or self.current_diff.is_binary:
                return None
            return True
        return super().check_action(action, parameters)

    def on_resize(self, event: events.Resize) -> None:
        # split-mode column widths depend on the panel width; re-render after resizes
        if self.current_diff is None or self.mode != "split":
            return
        if self._resize_timer is not None:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(
            0.25, lambda: self.current_diff and self._render_diff(self.current_diff)
        )

    def show_empty(self) -> None:
        self.current_diff = None
        self._change = None
        self._marked = set()
        self._hunk_offsets = []
        self._active_hunk = 0
        self.border_title = "Diff"
        log = self.query_one(RichLog)
        log.clear()
        log.write(Text("No local changes", style="dim"))
        self.screen.refresh_bindings()  # the n/p hunk keys gate on hunks existing

    @work(exclusive=True)
    async def _load(self, change: WorkingChange) -> None:
        try:
            if self._staged is None:
                text = await self.git.diff_file(change)
            else:  # staging mode: diff the requested side (index or worktree)
                text = await self.git.staging_diff(
                    change.path,
                    staged=self._staged,
                    untracked=change.status == "?",
                    old_path=change.old_path,
                )
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git diff")
            return
        diff = parse_diff(text)
        self.current_diff = diff
        self._change = change
        self._blame = None
        self._active_hunk = 0  # a fresh file starts at its first hunk
        # apply the pending commit intent now that the hunk count is known:
        # an explicit partial set wins, else a whole-file mark selects all hunks
        total = len(diff.hunks)
        if self._pending_partial is not None:
            self._marked = {i for i in self._pending_partial if 0 <= i < total}
        elif self._pending_selected:
            self._marked = set(range(total))
        else:
            self._marked = set()
        if self.annotate:
            self._load_blame(change)
        else:
            self._render_diff(diff)

    def _render_diff(self, diff: FileDiff, *, dark: bool | None = None) -> None:
        log = self.query_one(RichLog)
        log.clear()
        self._hunk_offsets = []
        try:
            if diff.is_binary:
                log.write(Text("Binary file — no text diff", style="dim"))
                return
            if not diff.hunks:
                log.write(Text("No changes vs HEAD", style="dim"))
                return
            blame = self._blame if self.annotate else None
            renderer = DiffRenderer(
                self._change.path if self._change else "",
                blame=blame,
                dark=self.app.current_theme.dark if dark is None else dark,
                theme_name=self.app.theme,
                marked=self._marked,
                mark_style=theme.primary_style(self.app.current_theme),
                active=self._active_hunk if len(diff.hunks) > 1 else None,
            )
            width = log.size.width - 2 if log.size.width > 10 else 120
            for line in renderer.render(diff, self.mode, width):
                log.write(line)
            log.scroll_home(animate=False)
            self._hunk_offsets = renderer.hunk_offsets
            log.refresh()
        finally:
            self._update_title()  # includes the "hunk i/n" cue once offsets are known
            self.screen.refresh_bindings()  # the n/p hunk keys gate on hunks existing
