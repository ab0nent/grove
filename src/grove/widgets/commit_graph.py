"""Center pane: the commit graph table (lanes, subject, author, date) with search."""

from __future__ import annotations

import re
from dataclasses import dataclass

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable, Input

from grove.git.graph import GraphBuilder, GraphRow
from grove.git.models import Commit
from grove.git.service import GitError, GitService

CHUNK_SIZE = 300
LOAD_MORE_THRESHOLD = 40
SEARCH_DEBOUNCE = 0.4
"""Each keystroke restarts this timer; the filter runs a git log, so don't fire per key."""
GRAPH_MAX_COLUMNS = 24
"""Rendered cap for the lane graph; merge-heavy repos can exceed 50 lanes,
which would crush the subject column. Clipped lanes are marked with »."""


@dataclass(frozen=True, slots=True)
class LogFilter:
    """Parsed search query: ``author:name``, ``code:string`` (pickaxe), a bare hash,
    or free text."""

    grep: str | None = None
    author: str | None = None
    sha: str | None = None
    pickaxe: str | None = None

    @property
    def active(self) -> bool:
        return bool(self.grep or self.author or self.sha or self.pickaxe)

    @classmethod
    def parse(cls, query: str) -> LogFilter:
        query = query.strip()
        if not query:
            return cls()
        if query.lower().startswith("author:"):
            return cls(author=query[len("author:"):].strip())
        if query.lower().startswith("code:"):
            return cls(pickaxe=query[len("code:"):].strip())
        if re.fullmatch(r"[0-9a-fA-F]{6,40}", query):
            return cls(sha=query)
        return cls(grep=query)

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
    if row.width > GRAPH_MAX_COLUMNS:
        text.truncate(GRAPH_MAX_COLUMNS - 2)
        text.append("»", style="dim")
        if row.lane >= GRAPH_MAX_COLUMNS - 2:
            text.append("●", style=lane_color(row.lane))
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
    BINDINGS = [
        ("slash", "focus_search", "Search"),
        ("y", "copy_sha", "Copy hash"),
        ("Y", "copy_subject", "Copy subject"),
    ]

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
        self._filter = LogFilter()
        self._skip = 0
        self._exhausted = False
        self._focus_on_load = True
        self._restore_sha: str | None = None
        self._resize_timer = None
        self._search_timer = None
        self._rendered_width = 0

    def compose(self) -> ComposeResult:
        yield Input(
            placeholder="Text, hash, author:name, or code:string — filters as you type",
            id="log-search",
        )
        yield DataTable(cursor_type="row", zebra_stripes=False)

    def on_mount(self) -> None:
        self.border_title = "Log: HEAD"
        table = self.query_one(DataTable)
        table.add_column(" ", key="graph")
        table.add_column("Subject", key="subject")
        table.add_column("Author", key="author")
        table.add_column("Date", key="date")
        self.set_ref("HEAD", focus=True)

    def set_ref(self, ref: str, *, focus: bool = False) -> None:
        # focus=False by default: selecting a branch in the tree must not steal
        # focus, or the tree's own key bindings (compare, copy) stop working
        self._ref = ref
        self._focus_on_load = focus
        self._restore_sha = None
        self._reload()

    def reload(self) -> None:
        """Background reload (auto-refresh): keep cursor position and don't steal focus."""
        self._focus_on_load = False
        table = self.query_one(DataTable)
        row = table.cursor_row
        self._restore_sha = self._rows[row].commit.sha if 0 <= row < len(self._rows) else None
        self._reload()

    def _reload(self) -> None:
        self._builder = GraphBuilder()
        self._rows = []
        self._skip = 0
        self._exhausted = False
        title = f"Log: {self._ref}"
        if self._filter.active:
            title += " (filtered)"
        self.border_title = title
        self.query_one(DataTable).clear()
        self.load_more()

    @work(exclusive=True)
    async def load_more(self) -> None:
        if self._exhausted:
            return
        try:
            if self._filter.sha:
                commits = await self.git.log(self._filter.sha, limit=1) if self._skip == 0 else []
            else:
                commits = await self.git.log(
                    self._ref,
                    limit=CHUNK_SIZE,
                    skip=self._skip,
                    grep=self._filter.grep,
                    author=self._filter.author,
                    pickaxe=self._filter.pickaxe,
                )
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git log")
            self._exhausted = True
            return
        self._skip += len(commits)
        if len(commits) < CHUNK_SIZE:
            self._exhausted = True
        if self._filter.active:
            # Filtered results are disjoint commits; lanes would be meaningless.
            rows = [
                GraphRow(commit=c, lane=0, above=(False,), below=(False,), closed=(), opened=())
                for c in commits
            ]
        else:
            rows = self._builder.add(commits)
        first_batch = not self._rows
        self._rows.extend(rows)
        table = self.query_one(DataTable)
        self._rendered_width = table.size.width
        subject_width = self._subject_width(rows)
        for row in rows:
            self._add_table_row(table, row, subject_width)
        if first_batch and self._rows:
            if self._focus_on_load:
                table.focus()
            restored = False
            if self._restore_sha is not None:
                try:
                    table.move_cursor(row=table.get_row_index(self._restore_sha), animate=False)
                    restored = True
                except Exception:
                    pass
                self._restore_sha = None
            if not restored:
                self.post_message(self.CommitSelected(self._rows[0].commit))

    def _add_table_row(self, table: DataTable, row: GraphRow, subject_width: int) -> None:
        commit = row.commit
        table.add_row(
            render_graph_cell(row),
            render_subject_cell(commit, subject_width),
            commit.author_name,
            commit.authored_at.strftime("%d.%m.%Y, %H:%M"),
            key=commit.sha,
        )

    def on_resize(self, event: events.Resize) -> None:
        # subjects are truncated to the width at load time; re-render after resizes
        if not self._rows or event.size.width == self._rendered_width:
            return
        if self._resize_timer is not None:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(0.25, self._rerender_rows)

    def _rerender_rows(self) -> None:
        table = self.query_one(DataTable)
        if not self._rows:
            return
        cursor = table.cursor_row
        sha = self._rows[cursor].commit.sha if 0 <= cursor < len(self._rows) else None
        self._rendered_width = table.size.width
        subject_width = self._subject_width([])
        table.clear()
        for row in self._rows:
            self._add_table_row(table, row, subject_width)
        if sha is not None:
            try:
                table.move_cursor(row=table.get_row_index(sha), animate=False)
            except Exception:
                pass

    def _subject_width(self, new_rows: list[GraphRow]) -> int:
        """Fit Subject into the remaining table width so Author and Date stay visible."""
        table = self.query_one(DataTable)
        graph = max((r.width for r in [*self._rows, *new_rows]), default=1)
        graph = min(graph, GRAPH_MAX_COLUMNS)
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

    def action_focus_search(self) -> None:
        self.query_one("#log-search", Input).focus()

    def _selected_commit(self) -> Commit | None:
        row = self.query_one(DataTable).cursor_row
        return self._rows[row].commit if 0 <= row < len(self._rows) else None

    def action_copy_sha(self) -> None:
        commit = self._selected_commit()
        if commit is not None:
            self.app.copy_to_clipboard(commit.sha)
            self.notify(f"Copied {commit.short_sha}", timeout=2)

    def action_copy_subject(self) -> None:
        commit = self._selected_commit()
        if commit is not None:
            self.app.copy_to_clipboard(commit.subject)
            self.notify("Copied subject", timeout=2)

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        if self._search_timer is not None:
            self._search_timer.stop()
        self._search_timer = self.set_timer(SEARCH_DEBOUNCE, self._apply_search)

    def _apply_search(self) -> None:
        self._search_timer = None
        new_filter = LogFilter.parse(self.query_one("#log-search", Input).value)
        if new_filter == self._filter:
            return
        self._filter = new_filter
        self._focus_on_load = False  # user is still typing; don't steal focus from the input
        self._reload()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        new_filter = LogFilter.parse(event.value)
        if new_filter != self._filter:
            self._filter = new_filter
            self._reload()
        self.query_one(DataTable).focus()

    def on_key(self, event) -> None:
        search = self.query_one("#log-search", Input)
        if event.key == "escape" and search.has_focus:
            event.stop()
            if self._filter.active or search.value:
                search.value = ""
                self._filter = LogFilter()
                self._reload()
            self.query_one(DataTable).focus()
