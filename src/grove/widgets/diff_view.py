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
                tooltip="Mark or unmark the hunk under the top of the view for a partial commit"),
    ]

    class HunkSelectionChanged(Message):
        """The user toggled a hunk mark; carries the file's full mark set and
        its current hunk count so the file list can show ●/◐ and the commit can
        route whole vs partial files."""

        def __init__(self, path: str, marked: set[int], total: int) -> None:
            self.path = path
            self.marked = marked
            self.total = total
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
    ) -> None:
        """Load a file's diff. *selected* / *partial* carry its commit intent
        (whole-file marked, or a specific partial hunk set), applied to the hunk
        marks once the diff — and thus the hunk count — is known."""
        self._pending_selected = selected
        self._pending_partial = partial
        self._load(change)

    def action_mark_hunk(self) -> None:
        if self.current_diff is None or self._change is None or not self._hunk_offsets:
            return
        index = self._current_hunk_index()
        if index is None:
            return
        if index in self._marked:
            self._marked.discard(index)
        else:
            self._marked.add(index)
        log = self.query_one(RichLog)
        y = round(log.scroll_y)  # _render_diff scrolls home; keep the reader in place
        self._render_diff(self.current_diff)
        log.scroll_to(y=y, animate=False)
        # the file list owns the authoritative marks and decides ●/◐ inclusion
        self.post_message(
            self.HunkSelectionChanged(
                self._change.path, set(self._marked), len(self.current_diff.hunks)
            )
        )

    def _current_hunk_index(self) -> int | None:
        """The hunk whose region contains the top of the viewport — the same
        'current hunk' notion the n/p navigation scrolls between."""
        if not self._hunk_offsets:
            return None
        y = round(self.query_one(RichLog).scroll_y)
        index = 0
        for i, offset in enumerate(self._hunk_offsets):
            if offset <= y:
                index = i
            else:
                break
        return index

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "mark_hunk":
            # only hunk-markable diffs: a tracked, non-conflicted, non-binary
            # file with hunks (an untracked file has no hunks against HEAD —
            # it commits whole from the file list)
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
        self.border_title = "Diff"
        log = self.query_one(RichLog)
        log.clear()
        log.write(Text("No local changes", style="dim"))
        self.screen.refresh_bindings()  # the n/p hunk keys gate on hunks existing

    @work(exclusive=True)
    async def _load(self, change: WorkingChange) -> None:
        try:
            text = await self.git.diff_file(change)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git diff")
            return
        diff = parse_diff(text)
        self.current_diff = diff
        self._change = change
        self._blame = None
        # apply the pending commit intent now that the hunk count is known:
        # an explicit partial set wins, else a whole-file mark selects all hunks
        total = len(diff.hunks)
        if self._pending_partial is not None:
            self._marked = {i for i in self._pending_partial if 0 <= i < total}
        elif self._pending_selected:
            self._marked = set(range(total))
        else:
            self._marked = set()
        added, removed = diff.stats
        self.border_title = f"{change.path}  [+{added} −{removed}]"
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
            )
            width = log.size.width - 2 if log.size.width > 10 else 120
            for line in renderer.render(diff, self.mode, width):
                log.write(line)
            log.scroll_home(animate=False)
            self._hunk_offsets = renderer.hunk_offsets
            log.refresh()
        finally:
            self.screen.refresh_bindings()  # the n/p hunk keys gate on hunks existing
