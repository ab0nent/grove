"""Right pane of Local Changes: diff viewer for the selected file (unified or split)."""

from __future__ import annotations

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.theme import Theme
from textual.widgets import RichLog

from grove.git.diff import FileDiff, parse_diff
from grove.git.models import BlameLine, WorkingChange
from grove.git.service import GitError, GitService
from grove.widgets.diff_render import HUNK_NAV_BINDINGS, DiffRenderer, HunkNavigation


class DiffPanel(HunkNavigation, Vertical):
    BINDINGS = HUNK_NAV_BINDINGS
    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self.current_diff: FileDiff | None = None
        self._change: WorkingChange | None = None
        self.mode = "unified"
        self.annotate = False
        self._blame: dict[int, BlameLine] | None = None
        self._resize_timer = None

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

    def show_change(self, change: WorkingChange) -> None:
        self._load(change)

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
            )
            width = log.size.width - 2 if log.size.width > 10 else 120
            for line in renderer.render(diff, self.mode, width):
                log.write(line)
            log.scroll_home(animate=False)
            self._hunk_offsets = renderer.hunk_offsets
            log.refresh()
        finally:
            self.screen.refresh_bindings()  # the n/p hunk keys gate on hunks existing
