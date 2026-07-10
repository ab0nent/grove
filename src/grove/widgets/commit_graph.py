"""Center pane: the commit graph table (lanes, subject, author, date) with search."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.theme import Theme
from textual.widgets import DataTable, Input

from grove.git.graph import GraphBuilder, GraphRow
from grove.git.models import Commit
from grove.git.service import ConflictError, GitError, GitService
from grove.ui import theme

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

LANE_COLORS = [
    theme.BLUE,
    theme.GREEN,
    theme.PURPLE,
    theme.CYAN,
    theme.YELLOW,
    theme.RED,
    "#8fb3a2",
]


def lane_color(lane: int, current_theme: Theme | None = None) -> str:
    if current_theme is not None:
        return theme.graph_lane_color(current_theme, lane)
    return LANE_COLORS[lane % len(LANE_COLORS)]


def render_graph_cell(row: GraphRow, current_theme: Theme | None = None) -> Text:
    connected = [row.lane, *row.closed, *row.opened]
    lo, hi = min(connected), max(connected)
    text = Text()
    for col in range(row.width):
        above = col < len(row.above) and row.above[col]
        below = col < len(row.below) and row.below[col]
        color = lane_color(col, current_theme)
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
            color = lane_color(row.lane, current_theme)
        else:
            char = " "
        text.append(char, style=color)
    if row.width > GRAPH_MAX_COLUMNS:
        text.truncate(GRAPH_MAX_COLUMNS - 2)
        text.append("»", style="dim")
        if row.lane >= GRAPH_MAX_COLUMNS - 2:
            text.append("●", style=lane_color(row.lane, current_theme))
    return text


def render_subject_cell(
    commit: Commit, max_width: int, current_theme: Theme | None = None
) -> Text:
    text = Text()
    head_style = theme.status_style(current_theme, "?", theme.YELLOW) if current_theme else theme.YELLOW
    ref_style = theme.status_style(current_theme, "M", theme.BLUE) if current_theme else theme.BLUE
    for ref in commit.refs:
        style = f"bold {head_style}" if ref == "HEAD" else f"bold {ref_style}"
        text.append(f"[{ref}] ", style=style)
    text.append(commit.subject)
    text.truncate(max(max_width, 20), overflow="ellipsis")
    return text


class CommitGraphPanel(Vertical):
    BINDINGS = [
        Binding("slash", "focus_search", "Search",
                tooltip="Search commits: free text, a hash, author:name, or code:string"),
        Binding("n", "new_branch", "New branch",
                tooltip="Create and check out a new branch at the selected commit"),
        Binding("p", "cherry_pick", "Cherry-pick",
                tooltip="Apply the selected commit onto the current branch (asks to confirm)"),
        Binding("r", "revert_commit", "Revert",
                tooltip="Create a new commit that undoes the selected commit (asks to confirm)"),
        Binding("z", "undo_commit", "Undo",
                tooltip="Undo the last commit, returning its changes to Local Changes "
                "(unpushed HEAD only)"),
        Binding("e", "edit_message", "Edit msg",
                tooltip="Reword the last commit's message (unpushed HEAD only)"),
        Binding("t", "edit_date", "Date",
                tooltip="Change the last commit's date (unpushed HEAD only)"),
        Binding("s", "squash", "Squash",
                tooltip="Squash the selected run of commits ending at HEAD into one "
                "(unpushed commits only)"),
        Binding("P", "push_up_to", "Push up to here", key_display="shift+p",
                tooltip="Push the current branch's commits up to and including this one to "
                "its upstream (asks to confirm; a plain push — git refuses a "
                "non-fast-forward)"),
        Binding("g", "summarize", "[AI] Summarize",
                tooltip="Summarize the selected commit with AI"),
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
        # Push-up-to-here gate state, refreshed by _refresh_push_state on every
        # reload: whether the current branch has an upstream, and the shas of the
        # commits not yet on it (@{u}..HEAD — the unpushed run).
        self._has_upstream = False
        self._outgoing_shas: set[str] = set()

    def compose(self) -> ComposeResult:
        yield Input(
            placeholder="Text, hash, author:name, or code:string — filters as you type",
            id="log-search",
            tooltip="Search commits: free text, a hash, author:name, or code:string "
            "(pickaxe) — enter applies, esc clears",
        )
        yield DataTable(cursor_type="row", zebra_stripes=False)

    def on_mount(self) -> None:
        self.border_title = "Log: HEAD"
        self.app.theme_changed_signal.subscribe(self, self._on_theme_changed)
        table = self.query_one(DataTable)
        table.add_column(" ", key="graph")
        table.add_column("Subject", key="subject")
        table.add_column("Author", key="author")
        table.add_column("Date", key="date")
        # focus=False: GroveApp.action_show_tab already focuses the table on
        # startup — grabbing focus when the first chunk lands would flip the
        # active tab back to Log if the user has already switched away
        self.set_ref("HEAD", focus=False)

    def _on_theme_changed(self, _: Theme) -> None:
        self._rerender_rows()

    def set_ref(self, ref: str, *, focus: bool = False) -> None:
        # focus=False by default: selecting a branch in the tree must not steal
        # focus, or the tree's own key bindings (compare, checkout) stop working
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
        self.screen.refresh_bindings()  # the table is empty until load_more lands
        self.load_more()
        self._refresh_push_state()  # recompute the push-up-to-here gate for this ref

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
            failed_ref = self._ref
            if failed_ref != "HEAD" and not await self.git.ref_exists(failed_ref):
                # the filtered branch was renamed or deleted (in Grove or
                # outside): drop the stale filter instead of erroring on
                # every refresh
                if self._ref == failed_ref:  # nothing retargeted the log meanwhile
                    self.notify(f"{failed_ref} no longer exists — showing HEAD", timeout=3)
                    self.set_ref("HEAD")
                return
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
        if not self.query(DataTable):
            return  # teardown/reload can prune children after git log returned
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
        # rows landing in a previously empty table don't move the cursor, so
        # no RowHighlighted fires — refresh the selection-gated keys explicitly
        self.screen.refresh_bindings()

    @work(group="push-state", exclusive=True)
    async def _refresh_push_state(self) -> None:
        """Recompute the push-up-to-here gate: an upstream must exist and the
        selected commit must be unpushed (in @{u}..HEAD). Cheap enough to run on
        every reload; refresh_bindings() then lets check_action read the cache."""
        try:
            upstream = await self.git.upstream_of_head()
            outgoing = await self.git.outgoing_commits() if upstream else []
        except GitError:
            upstream, outgoing = None, []
        if not self.is_mounted:
            return
        self._has_upstream = upstream is not None
        self._outgoing_shas = {c.sha for c in outgoing}
        self.screen.refresh_bindings()

    def _add_table_row(self, table: DataTable, row: GraphRow, subject_width: int) -> None:
        commit = row.commit
        current_theme = self.app.current_theme
        table.add_row(
            render_graph_cell(row, current_theme),
            render_subject_cell(commit, subject_width, current_theme),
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
        # the history keys are gated on the highlighted commit (check_action),
        # and gates only re-evaluate on an explicit refresh
        self.screen.refresh_bindings()

    def action_focus_search(self) -> None:
        self.query_one("#log-search", Input).focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """The history keys follow the selected commit (JetBrains-style) —
        the highlight handler, _reload, and load_more call refresh_bindings()
        so the footer tracks the cursor and reloads."""
        try:
            if self.screen.focused is self.query_one("#log-search", Input):
                return None  # keys type into the search input, not the graph
        except NoMatches:
            return None  # children not composed yet
        if action == "summarize":
            if not self.app.ai_available:
                return None  # hide the footer key while AI is off
            return (self._selected_commit() is not None) or None
        if action == "new_branch":
            return (self._selected_commit() is not None) or None
        if action in ("cherry_pick", "revert_commit"):
            commit = self._selected_commit()
            # merge commits are refused (no -m is ever passed)
            return (commit is not None and not commit.is_merge) or None
        if action in ("undo_commit", "edit_message", "edit_date"):
            commit = self._selected_commit()
            if commit is None or "HEAD" not in commit.refs:
                return None  # these rewrite the tip of the current branch only
            if action == "undo_commit" and (commit.is_merge or not commit.parents):
                return None  # merge and root commits are refused
            return True
        if action == "squash":
            return self._squashable() or None
        if action == "push_up_to":
            commit = self._selected_commit()
            # an upstream must exist (this never publishes; a detached HEAD has
            # none either), and the commit must be unpushed — in @{u}..HEAD
            if commit is None or not self._has_upstream:
                return None
            return (commit.sha in self._outgoing_shas) or None
        return True

    def _squashable(self) -> bool:
        """Whether the selected run — the cursor commit up to the newest row —
        is one squash could take: at least two commits, ending at HEAD, no
        merges, and no active filter (filtered rows aren't contiguous history)."""
        index = self._selected_index()
        if index < 1 or self._filter.active:
            return False
        run = [row.commit for row in self._rows[: index + 1]]
        return "HEAD" in run[0].refs and not any(commit.is_merge for commit in run)

    def action_summarize(self) -> None:
        # the details panel already tracks the selected commit (via
        # CommitSelected) and owns the summary cache and progress strip, so
        # delegate instead of duplicating the AI worker here
        from grove.widgets.commit_details import CommitDetailsPanel

        self.screen.query_one(CommitDetailsPanel).action_summarize()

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

    # --- history editing: the sanctioned mutations reachable from the Log tab ---

    def _selected_index(self) -> int:
        row = self.query_one(DataTable).cursor_row
        return row if 0 <= row < len(self._rows) else -1

    def _selected_commit(self) -> Commit | None:
        index = self._selected_index()
        return self._rows[index].commit if index >= 0 else None

    def _selected_head(self, what: str) -> Commit | None:
        """The selected commit if it is the checked-out HEAD, else notify —
        undo/reword/redate only ever rewrite the tip of the current branch."""
        commit = self._selected_commit()
        if commit is None:
            return None
        if "HEAD" in commit.refs:
            return commit
        self.notify(f"{what} works on the current HEAD commit only", timeout=3)
        return None

    def action_new_branch(self) -> None:
        # create_branch is the same sanctioned mutation the branch tree uses —
        # the graph just passes the selected commit as the start point (the
        # JetBrains "New Branch from here"); the name prompt is the confirmation
        from grove.widgets.branch_modal import BranchNameModal

        commit = self._selected_commit()
        if commit is None:
            return

        def on_name(name: str | None) -> None:
            if name:
                self._mutate(
                    lambda: self.git.create_branch(name, commit.sha),
                    f"Created and checked out {name} at {commit.short_sha}",
                    "new branch",
                )

        self.app.push_screen(
            BranchNameModal(
                f"New branch from {commit.short_sha} “{commit.subject}”:",
                title="New Branch",
            ),
            on_name,
        )

    def action_cherry_pick(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        commit = self._selected_commit()
        if commit is None:
            return
        if commit.is_merge:
            self.notify("Cannot cherry-pick a merge commit", timeout=3)
            return

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.cherry_pick(commit.sha),
                    f"Cherry-picked {commit.short_sha} onto the current branch",
                    "cherry-pick",
                    resolvable=lambda: self.git.cherry_pick(commit.sha, keep_conflicts=True),
                )

        self.app.push_screen(
            ConfirmModal(
                f"Cherry-pick commit {commit.short_sha} “{commit.subject}” onto the "
                "current branch?\n\nOn conflict you can resolve in Grove or abort.",
                title="Cherry-pick",
            ),
            on_result,
        )

    def action_revert_commit(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        commit = self._selected_commit()
        if commit is None:
            return
        if commit.is_merge:
            self.notify("Cannot revert a merge commit", timeout=3)
            return

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.revert_commit(commit.sha),
                    f"Reverted {commit.short_sha} with a new commit",
                    "revert",
                    resolvable=lambda: self.git.revert_commit(commit.sha, keep_conflicts=True),
                )

        self.app.push_screen(
            ConfirmModal(
                f"Revert commit {commit.short_sha} “{commit.subject}”?\n\n"
                "A new commit undoing its changes is created; "
                "on conflict you can resolve in Grove or abort.",
                title="Revert",
            ),
            on_result,
        )

    def action_undo_commit(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        commit = self._selected_head("Undo")
        if commit is None:
            return
        if commit.is_merge:
            self.notify("Cannot undo a merge commit", timeout=3)
            return

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.undo_commit(commit.sha),
                    f"Undid {commit.short_sha} — its changes are back in Local Changes",
                    "undo commit",
                )

        self.app.push_screen(
            ConfirmModal(
                f"Undo commit {commit.short_sha} “{commit.subject}”?\n\n"
                "Its changes return to Local Changes as uncommitted edits.",
                title="Undo commit",
            ),
            on_result,
        )

    def action_edit_message(self) -> None:
        commit = self._selected_head("Edit message")
        if commit is not None:
            self._prompt_message(commit)

    @work(group="history-prompt")
    async def _prompt_message(self, commit: Commit) -> None:
        from grove.widgets.message_modal import MessageModal

        try:
            current = await self.git.commit_message(commit.sha)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git show")
            return

        def on_message(message: str | None) -> None:
            if message and message != current:
                self._mutate(
                    lambda: self.git.amend_message(commit.sha, message),
                    f"Edited message of {commit.short_sha}",
                    "edit message",
                )

        self.app.push_screen(
            MessageModal(
                f"Edit the message of {commit.short_sha}",
                initial=current,
                title="Edit Message",
            ),
            on_message,
        )

    def action_edit_date(self) -> None:
        from grove.widgets.date_modal import DateModal

        commit = self._selected_head("Change date")
        if commit is None:
            return

        def on_date(when) -> None:
            if when is not None:
                self._mutate(
                    lambda: self.git.amend_date(commit.sha, when),
                    f"Changed date of {commit.short_sha}",
                    "change date",
                )

        self.app.push_screen(
            DateModal(
                f"Change date and time of {commit.short_sha} “{commit.subject}”",
                initial=commit.authored_at,
            ),
            on_date,
        )

    def action_squash(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        if self._filter.active:
            self.notify("Clear the search filter to squash", timeout=3)
            return
        if index == 0:
            self.notify("Select the oldest commit of the run to squash (at least two)", timeout=3)
            return
        run = [row.commit for row in self._rows[: index + 1]]
        if "HEAD" not in run[0].refs:
            self.notify("Squash works on the run of commits ending at HEAD", timeout=3)
            return
        if any(c.is_merge for c in run):
            self.notify("Cannot squash across a merge commit", timeout=3)
            return
        self._prompt_squash(run)

    @work(group="history-prompt")
    async def _prompt_squash(self, run: list[Commit]) -> None:
        from grove.widgets.message_modal import MessageModal

        try:
            messages = await self.git.commit_messages([c.sha for c in reversed(run)])
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git log")
            return
        count = len(run)

        def on_message(message: str | None) -> None:
            if message:
                self._mutate(
                    lambda: self.git.squash_commits([c.sha for c in run], message),
                    f"Squashed {count} commits into one",
                    "squash",
                )

        self.app.push_screen(
            MessageModal(
                f"Squash the last {count} commits ({run[-1].short_sha}…{run[0].short_sha}) "
                "into one?",
                initial="\n\n".join(dict.fromkeys(messages)),  # oldest first, deduplicated
                title="Squash",
            ),
            on_message,
        )

    def action_push_up_to(self) -> None:
        commit = self._selected_commit()
        if commit is not None:
            self._begin_push_up_to(commit)

    @work(group="history-mutate")
    async def _begin_push_up_to(self, commit: Commit) -> None:
        """Confirm via the Outgoing preview scoped to @{u}..<sha>, then push up
        to (and including) the selected commit. Reuses Step 3's OutgoingScreen;
        push_up_to itself is the sanctioned single-branch fast-forward push."""
        try:
            upstream = await self.git.upstream_of_head()
        except GitError:
            upstream = None
        if upstream is None:
            self.notify("The current branch has no upstream to push to", timeout=3)
            return
        branch = await self.git.current_branch()
        from grove.widgets.outgoing_screen import OutgoingScreen

        def on_confirm(result: str | None) -> None:
            # only "push" — the preview never offers force in up-to mode
            if result == "push":
                self._mutate(
                    lambda: self.git.push_up_to(commit.sha),
                    f"Pushed {branch} up to {commit.short_sha}",
                    "push up to here",
                )

        self.app.push_screen(
            OutgoingScreen(self.git, branch, upstream, up_to=commit.sha), on_confirm
        )

    @work(group="history-mutate")
    async def _mutate(
        self,
        action: Callable[[], Awaitable[None]],
        done: str,
        title: str,
        resolvable: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        try:
            await action()
        except ConflictError as error:
            from grove.widgets.conflict_modal import ConflictReportModal

            # the pick/revert already aborted — repo unchanged. When resolvable
            # (cherry-pick/revert), the modal offers Resolve → re-run keeping the
            # conflicts via the app's shared resolve worker.
            operation = error.operation  # except-scoped name; bind before the closure

            def on_result(resolve: bool | None) -> None:
                if resolve and resolvable is not None:
                    self.app.begin_conflict_resolve(operation, resolvable)

            self.app.push_screen(
                ConflictReportModal(error, resolvable=resolvable is not None), on_result
            )
            return
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=title)
            return
        self.notify(done, timeout=3)
        self.app.refresh_all()  # history changed: reload branches, log, and local changes

    def on_key(self, event) -> None:
        search = self.query_one("#log-search", Input)
        if event.key == "escape" and search.has_focus:
            event.stop()
            if self._filter.active or search.value:
                search.value = ""
                self._filter = LogFilter()
                self._reload()
            self.query_one(DataTable).focus()
