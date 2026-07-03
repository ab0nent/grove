"""Center pane: the commit graph table (lanes, subject, author, date)."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable

from grove.git.graph import GraphBuilder, GraphRow
from grove.git.models import Commit
from grove.git.service import GitError, GitService

CHUNK_SIZE = 300
LOAD_MORE_THRESHOLD = 40

LANE_COLORS = ["#98c379", "#d19a66", "#61afef", "#c678dd", "#56b6c2", "#e06c75", "#e5c07b"]


def lane_color(lane: int) -> str:
    return LANE_COLORS[lane % len(LANE_COLORS)]


def render_graph_cell(row: GraphRow) -> Text:
    connected = [row.lane, *row.closed, *row.opened]
    lo, hi = min(connected), max(connected)
    text = Text()
    for col in range(row.width):
        above = col < len(row.above) and row.above[col]
        below = col < len(row.below) and row.below[col]
        color = lane_color(col)
        if col == row.lane:
            char = "●"
        elif col in row.opened and (above or col in row.closed):
            char = "┤" if col > row.lane else "├"
        elif col in row.closed:
            char = "╯" if col > row.lane else "╰"
        elif col in row.opened:
            char = "╮" if col > row.lane else "╭"
        elif above and below:
            char = "│"
        elif lo < col < hi:
            char = "─"
            color = lane_color(row.lane)
        else:
            char = " "
        text.append(char, style=color)
    return text


def render_subject_cell(commit: Commit, max_width: int) -> Text:
    text = Text()
    for ref in commit.refs:
        style = "bold #e5c07b" if ref == "HEAD" else "bold #56b6c2"
        text.append(f"[{ref}] ", style=style)
    text.append(commit.subject)
    text.truncate(max(max_width, 20), overflow="ellipsis")
    return text


class CommitGraphPanel(Vertical):
    class CommitSelected(Message):
        def __init__(self, commit: Commit) -> None:
            self.commit = commit
            super().__init__()

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._builder = GraphBuilder()
        self._rows: list[GraphRow] = []
        self._ref = "HEAD"
        self._skip = 0
        self._exhausted = False

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", zebra_stripes=False)

    def on_mount(self) -> None:
        self.border_title = "Log: HEAD"
        table = self.query_one(DataTable)
        table.add_column(" ", key="graph")
        table.add_column("Subject", key="subject")
        table.add_column("Author", key="author")
        table.add_column("Date", key="date")
        self.set_ref("HEAD")

    def set_ref(self, ref: str) -> None:
        self._ref = ref
        self._builder = GraphBuilder()
        self._rows = []
        self._skip = 0
        self._exhausted = False
        self.border_title = f"Log: {ref}"
        self.query_one(DataTable).clear()
        self.load_more()

    @work(exclusive=True)
    async def load_more(self) -> None:
        if self._exhausted:
            return
        try:
            commits = await self.git.log(self._ref, limit=CHUNK_SIZE, skip=self._skip)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git log")
            self._exhausted = True
            return
        self._skip += len(commits)
        if len(commits) < CHUNK_SIZE:
            self._exhausted = True
        rows = self._builder.add(commits)
        first_batch = not self._rows
        self._rows.extend(rows)
        table = self.query_one(DataTable)
        subject_width = self._subject_width(rows)
        for row in rows:
            commit = row.commit
            table.add_row(
                render_graph_cell(row),
                render_subject_cell(commit, subject_width),
                commit.author_name,
                commit.authored_at.strftime("%d.%m.%Y, %H:%M"),
                key=commit.sha,
            )
        if first_batch and self._rows:
            table.focus()
            self.post_message(self.CommitSelected(self._rows[0].commit))

    def _subject_width(self, new_rows: list[GraphRow]) -> int:
        """Fit Subject into the remaining table width so Author and Date stay visible."""
        table = self.query_one(DataTable)
        graph = max((r.width for r in [*self._rows, *new_rows]), default=1)
        author = max((len(r.commit.author_name) for r in [*self._rows, *new_rows]), default=10)
        date = 17
        padding = 4 * 2 * table.cell_padding + 2  # 4 columns + scrollbar
        return table.size.width - graph - min(author, 24) - date - padding

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        index = event.cursor_row
        if index < 0 or index >= len(self._rows):
            return
        if not self._exhausted and index >= len(self._rows) - LOAD_MORE_THRESHOLD:
            self.load_more()
        self.post_message(self.CommitSelected(self._rows[index].commit))
