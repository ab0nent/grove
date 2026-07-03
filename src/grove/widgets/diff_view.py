"""Right pane of Local Changes: unified diff viewer for the selected file."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import RichLog

from grove.git.diff import FileDiff, parse_diff
from grove.git.models import WorkingChange
from grove.git.service import GitError, GitService

ADD_STYLE = "#98c379 on #1e2f1c"
DEL_STYLE = "#e06c75 on #362020"
HUNK_STYLE = "italic #56b6c2 on #1c2430"
GUTTER_WIDTH = 12


def render_diff_lines(diff: FileDiff) -> list[Text]:
    lines: list[Text] = []
    for hunk in diff.hunks:
        lines.append(Text(hunk.header, style=HUNK_STYLE))
        for line in hunk.lines:
            old = f"{line.old:>5}" if line.old is not None else "     "
            new = f"{line.new:>5}" if line.new is not None else "     "
            if line.kind == "meta":
                lines.append(Text(f"{'':{GUTTER_WIDTH}}{line.text}", style="dim"))
                continue
            marker = {"add": "+", "del": "-"}.get(line.kind, " ")
            rendered = Text(f"{old} {new} ", style="dim")
            style = {"add": ADD_STYLE, "del": DEL_STYLE}.get(line.kind, "")
            rendered.append(f"{marker} {line.text}", style=style)
            lines.append(rendered)
        lines.append(Text())
    return lines


class DiffPanel(Vertical):
    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self.current_diff: FileDiff | None = None

    def compose(self) -> ComposeResult:
        yield RichLog(highlight=False, markup=False, auto_scroll=False, wrap=False)

    def on_mount(self) -> None:
        self.border_title = "Diff"

    def show_change(self, change: WorkingChange) -> None:
        self._load(change)

    def show_empty(self) -> None:
        self.current_diff = None
        self.border_title = "Diff"
        log = self.query_one(RichLog)
        log.clear()
        log.write(Text("No local changes", style="dim"))

    @work(exclusive=True)
    async def _load(self, change: WorkingChange) -> None:
        try:
            text = await self.git.diff_file(change)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git diff")
            return
        diff = parse_diff(text)
        self.current_diff = diff
        added, removed = diff.stats
        self.border_title = f"{change.path}  [+{added} −{removed}]"
        log = self.query_one(RichLog)
        log.clear()
        if diff.is_binary:
            log.write(Text("Binary file — no text diff", style="dim"))
            return
        if not diff.hunks:
            log.write(Text("No changes vs HEAD", style="dim"))
            return
        for line in render_diff_lines(diff):
            log.write(line)
        log.scroll_home(animate=False)
