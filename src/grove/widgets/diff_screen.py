"""Modal screen showing one file's diff within a commit (opened from Commit Details)."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import RichLog, Static

from grove.git.diff import FileDiff, parse_diff
from grove.git.models import BlameLine, Commit, FileChange
from grove.git.service import GitError, GitService
from grove.widgets.diff_render import HUNK_NAV_BINDINGS, DiffRenderer, HunkNavigation
from grove.widgets.footer import GroveFooter


class CommitDiffScreen(HunkNavigation, ModalScreen[None]):
    BINDINGS = [
        *HUNK_NAV_BINDINGS,
        Binding("s", "toggle_layout", "Split/unified",
                tooltip="Switch the diff between unified and side-by-side layout"),
        Binding("a", "toggle_annotations", "Annotate",
                tooltip="Toggle per-line blame annotations (date, author, commit)"),
        Binding("escape", "dismiss", "Close", tooltip="Close this screen"),
        Binding("q", "dismiss", "Close", show=False),
    ]

    DEFAULT_CSS = """
    CommitDiffScreen {
        align: center middle;
        background: $background 60%;
    }
    #diff-modal {
        width: 90%;
        height: 90%;
        border: round $primary;
        border-title-color: $text;
        border-subtitle-color: $text-muted;
        background: $surface;
    }
    #diff-modal RichLog {
        height: 1fr;
        background: $surface;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
    }
    #diff-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    """

    def __init__(self, git: GitService, commit: Commit, change: FileChange) -> None:
        super().__init__()
        self.git = git
        self.commit = commit
        self.change = change
        self.current_diff: FileDiff | None = None
        self.mode = "unified"
        self.annotate = False
        self._blame: dict[int, BlameLine] | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="diff-modal"):
            close = Static("[@click=screen.dismiss]✕ close[/]", classes="modal-close")
            close.tooltip = "Close (esc)"
            yield close
            yield RichLog(highlight=False, markup=False, auto_scroll=False, wrap=False)
            yield GroveFooter()

    def on_mount(self) -> None:
        container = self.query_one("#diff-modal", Vertical)
        container.border_title = f"{self.change.path} — {self.commit.short_sha}"
        self._update_subtitle()
        self.query_one(RichLog).focus()
        self._load()

    def _update_subtitle(self) -> None:
        annotations = "on" if self.annotate else "off"
        self.query_one("#diff-modal", Vertical).border_subtitle = (
            f"{self.mode} (s) · annotations {annotations} (a) · Esc to close"
        )

    def action_toggle_layout(self) -> None:
        self.mode = "split" if self.mode == "unified" else "unified"
        self._update_subtitle()
        if self.current_diff is not None:
            self._render_diff(self.current_diff)

    def action_toggle_annotations(self) -> None:
        self.annotate = not self.annotate
        self._update_subtitle()
        if self.current_diff is None:
            return
        if self.annotate and self._blame is None:
            self._load_blame()
        else:
            self._render_diff(self.current_diff)

    @work(exclusive=True, group="blame")
    async def _load_blame(self) -> None:
        try:
            self._blame = await self.git.blame(self.change.path, rev=self.commit.sha)
        except GitError as error:
            self.annotate = False
            self._update_subtitle()
            self.notify(error.stderr.strip() or str(error), severity="error", title="git blame")
            return
        if self.current_diff is not None:
            self._render_diff(self.current_diff)

    @work(exclusive=True)
    async def _load(self) -> None:
        try:
            text = await self.git.commit_file_diff(self.commit, self.change)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git diff")
            return
        diff = parse_diff(text)
        self.current_diff = diff
        added, removed = diff.stats
        self.query_one("#diff-modal", Vertical).border_title = (
            f"{self.change.path} — {self.commit.short_sha}  [+{added} −{removed}]"
        )
        self._render_diff(diff)

    def _render_diff(self, diff: FileDiff) -> None:
        log = self.query_one(RichLog)
        log.clear()
        self._hunk_offsets = []
        try:
            if diff.is_binary:
                log.write(Text("Binary file — no text diff", style="dim"))
                return
            if not diff.hunks:
                log.write(Text("No text changes in this commit", style="dim"))
                return
            blame = self._blame if self.annotate else None
            renderer = DiffRenderer(
                self.change.path,
                blame=blame,
                dark=self.app.current_theme.dark,
                theme_name=self.app.theme,
            )
            width = log.size.width - 2 if log.size.width > 10 else 140
            for line in renderer.render(diff, self.mode, width):
                log.write(line)
            log.scroll_home(animate=False)
            self._hunk_offsets = renderer.hunk_offsets
        finally:
            self.refresh_bindings()  # the n/p hunk keys gate on hunks existing
