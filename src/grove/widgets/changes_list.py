"""Left pane of Local Changes: the list of uncommitted files."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import PurePosixPath

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.theme import Theme
from textual.widgets import DataTable, Static

from grove.git.models import StagingChange, WorkingChange
from grove.git.service import GitError, GitService
from grove.state import GroveState
from grove.ui import theme
from grove.widgets.ai_progress import AIProgress
from grove.widgets.ai_summary_card import AISummaryCard
from grove.widgets.commit_panel import CommitPanel

STATUS_STYLES = {
    "A": theme.GREEN,
    "M": theme.BLUE,
    "D": "dim strike",
    "R": theme.CYAN,
    "T": theme.PURPLE,
    "?": theme.YELLOW,
    "U": theme.RED,
}

# status → legend word, in display order; each word renders in its own color
LEGEND_STATUSES = [
    ("M", "modified"),
    ("A", "added"),
    ("D", "deleted"),
    ("R", "renamed"),
    ("T", "typechange"),
    ("?", "untracked"),
    ("U", "conflict"),
]


def legend_text() -> Text:
    """Two-line key for the file list: what the colors mean, what a mark means."""
    text = Text()
    text.append("● ", style=theme.PRIMARY)
    text.append("whole file · ", style="dim")
    text.append("◐ ", style=theme.PRIMARY)
    text.append("some hunks in commit/stash · space (un)selects, mark hunks in the diff\n",
                style="dim")
    for index, (status, word) in enumerate(LEGEND_STATUSES):
        if index:
            text.append(" ")
        text.append(word, style=STATUS_STYLES[status])
    return text


def themed_legend_text(current_theme: Theme) -> Text:
    text = Text()
    primary = theme.primary_style(current_theme)
    text.append("● ", style=primary)
    text.append("whole file · ", style="dim")
    text.append("◐ ", style=primary)
    text.append("some hunks in commit/stash · space (un)selects, mark hunks in the diff\n",
                style="dim")
    for index, (status, word) in enumerate(LEGEND_STATUSES):
        if index:
            text.append(" ")
        text.append(
            word,
            style=theme.status_style(current_theme, status, STATUS_STYLES[status]),
        )
    return text


def staging_legend_text(current_theme: Theme) -> Text:
    """Legend for opt-in staging mode: no marks — the index is the selection.
    Explains that space stages/unstages and Commit takes exactly the staged set,
    then the same status-color key as the classic legend."""
    text = Text()
    primary = theme.primary_style(current_theme)
    text.append("Staging mode", style=primary)
    text.append(
        " · space stages/unstages the file (or a whole section on its header) · "
        "Commit takes exactly the staged set\n",
        style="dim",
    )
    for index, (status, word) in enumerate(LEGEND_STATUSES):
        if index:
            text.append(" ")
        text.append(
            word,
            style=theme.status_style(current_theme, status, STATUS_STYLES[status]),
        )
    return text


def render_change(
    change: WorkingChange,
    selected: bool = False,
    current_theme: Theme | None = None,
    partial: bool = False,
) -> Text:
    path = PurePosixPath(change.path)
    primary = theme.primary_style(current_theme) if current_theme else theme.PRIMARY
    status_style = (
        theme.status_style(current_theme, change.status, STATUS_STYLES.get(change.status, ""))
        if current_theme
        else STATUS_STYLES.get(change.status, "")
    )
    # ◐ = only some hunks of this file are in the commit; ● = the whole file
    marker = "◐ " if partial else "● " if selected else "  "
    text = Text(marker, style=primary)
    text.append(path.name, style=status_style)
    parent = str(path.parent)
    if parent != ".":
        text.append(f"  {parent}", style="dim")
    if change.old_path:
        text.append(f"  ← {change.old_path}", style="dim italic")
    return text


class ChangesListPanel(Vertical):
    BINDINGS = [
        Binding("space", "toggle_select", "Select",
                tooltip="Mark or unmark the file (or a whole changelist on a header) "
                "— a commit takes exactly the marked files"),
        Binding("c", "commit", "Commit",
                tooltip="Focus the commit message editor below the file list"),
        Binding("n", "new_changelist", "New list",
                tooltip="Create a new changelist — a local-only bucket for grouping "
                "changed files (no git mutation)"),
        Binding("v", "move_to_changelist", "Move to list",
                tooltip="Move the selected file into another changelist (local-only "
                "grouping; the commit still takes marked files)"),
        Binding("m", "rename_changelist", "Rename list",
                tooltip="Rename the selected changelist"),
        # priority: beat the DataTable's own hidden enter (select_cursor) on a
        # header row; gated off on file rows so enter falls back to the table
        Binding("enter", "set_active_changelist", "Set active", priority=True,
                tooltip="Make the selected changelist the active one — unassigned "
                "changed files fall into it"),
        Binding("s", "stash", "Stash",
                tooltip="Stash all local changes (asks for an optional message)"),
        Binding("t", "track", "Add to VCS",
                tooltip="Start tracking the selected untracked file (git add)"),
        Binding("u", "untrack", "Untrack",
                tooltip="Stop tracking a newly added file — it stays on disk"),
        Binding("i", "ignore", "Ignore",
                tooltip="Add the selected untracked file to the repo's .gitignore"),
        Binding("x", "delete", "Delete",
                tooltip="Delete the selected untracked file from disk, or delete the "
                "selected changelist (asks to confirm)"),
        Binding("z", "rollback", "Rollback",
                tooltip="Discard the file's uncommitted changes, restoring HEAD (asks to confirm)"),
        Binding("r", "resolve_conflict", "Resolve",
                tooltip="Resolve the conflicted file — accept ours/theirs, edit in "
                "Explorer, or mark it resolved"),
        Binding("h", "file_history", "History",
                tooltip="Show the selected file's commit history"),
        Binding("o", "open_in_explorer", "Explorer",
                tooltip="Open the selected file in the Explorer tab's editor"),
    ]

    class FileSelected(Message):
        def __init__(self, change: WorkingChange, staged: bool | None = None) -> None:
            self.change = change
            # in staging mode, which side the diff panel should show (True
            # staged, False unstaged); None in classic mode (combined diff)
            self.staged = staged
            super().__init__()

    class Emptied(Message):
        pass

    class BranchLoaded(Message):
        def __init__(self, branch: str) -> None:
            self.branch = branch
            super().__init__()

    class ConflictResolved(Message):
        """A conflicted file was resolved/marked — the pending-operation banner
        must recount so Continue can enable once the last conflict is gone."""

    # row-key prefix for a changelist header row; a null byte can't appear in a
    # path, so header keys never collide with file (path) keys
    _HEADER_PREFIX = "\x00cl\x00"
    # staging-mode row keys (Step 12): a section-header prefix and a separator
    # that encodes the section into a file row's key, so a file staged *and*
    # modified in the worktree can appear in both the Staged and Unstaged
    # sections without a key collision
    _SECTION_PREFIX = "\x00sec\x00"
    _SFILE_SEP = "\x00"
    _SECTIONS = ("Staged", "Unstaged", "Untracked")

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._changes: list[WorkingChange] = []
        # opt-in staging mode (Step 12): read from config at mount. When on, the
        # list splits into Staged / Unstaged / Untracked sections over the index
        # instead of the classic mark-based commit; _staging holds the split read
        self._staging_mode = False
        self._staging: list[StagingChange] = []
        # local-only changelists (grouping over the mark model); loaded on mount
        self._state = GroveState()
        # the current display order of the DataTable's rows, each ("header",
        # name) or ("file", path) — headers appear only with >1 changelist
        self._rows: list[tuple[str, str]] = []
        self._selected: set[str] = set()
        # paths the user explicitly unmarked — tracked files are marked by
        # default (JetBrains-style), so refreshes must not re-mark these
        self._unmarked: set[str] = set()
        # per-path partial hunk selection (Step 6): the hunk indices to commit
        # for a file whose diff the user marked hunk-by-hunk. A key is present
        # only for a genuine partial (0 < selected < total); such a file is
        # always in _selected and renders ◐. Reset conservatively on refresh.
        self._hunk_marks: dict[str, set[int]] = {}
        self._loaded = False

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", show_header=False)
        legend = Static(themed_legend_text(self.app.current_theme), id="changes-legend")
        legend.border_title = "Legend"  # rendered on the section's top border
        legend.display = False  # shown by refresh_status once there are changes
        yield legend
        panel = CommitPanel()
        panel.display = False
        yield panel
        # the commit-message draft's strip; the id disambiguates it from the
        # AIProgress embedded in the summary card below
        yield AIProgress(id="draft-progress")
        # the working-tree summary lands here, below the commit section —
        # mirroring the card under the commit details in the Log tab
        yield AISummaryCard()

    def on_mount(self) -> None:
        self.border_title = "Changes"
        self._staging_mode = self.app.config.staging_mode
        self._state = GroveState.load(self.git.repo_path)
        self.app.theme_changed_signal.subscribe(self, self._on_theme_changed)
        self.query_one(DataTable).add_column("file", key="file")
        if self._staging_mode:
            self.query_one("#changes-legend", Static).update(
                staging_legend_text(self.app.current_theme)
            )
        else:
            # classic mode reads status as combined — warn once (this session)
            # if the index already carries staged content the user set elsewhere
            self._warn_if_index_dirty()
        self.refresh_status()

    def _on_theme_changed(self, current_theme: Theme) -> None:
        legend = staging_legend_text(current_theme) if self._staging_mode \
            else themed_legend_text(current_theme)
        self.query_one("#changes-legend", Static).update(legend)
        self._render_rows()

    @work(exclusive=True, group="index-warn")
    async def _warn_if_index_dirty(self) -> None:
        try:
            dirty = await self.git.has_staged_changes()
        except GitError:
            return
        if not self.is_mounted or not dirty:
            return
        self.notify(
            "Staged changes detected. Grove (classic mode) reads status as "
            "combined and will include them when you commit — enable staging_mode "
            "in the config file to manage the index directly.",
            title="Staging", timeout=8,
        )

    def set_staging_mode(self, enabled: bool) -> None:
        """Flip staging mode at runtime (the command-palette switcher). Classic's
        mark model and staging's index split share no state, so drop everything
        the other mode owns and rebuild from scratch — ``_loaded = False`` forces
        ``refresh_status`` past its no-change guard. Mirrors ``on_mount``'s legend
        choice and its classic-mode index-dirty warning."""
        if enabled == self._staging_mode:
            return
        self._staging_mode = enabled
        self._selected.clear()
        self._unmarked.clear()
        self._hunk_marks.clear()
        self._changes = []
        self._staging = []
        self._rows = []
        self._loaded = False
        self.query_one(CommitPanel).clear_message()
        self.query_one("#changes-legend", Static).update(
            staging_legend_text(self.app.current_theme)
            if enabled
            else themed_legend_text(self.app.current_theme)
        )
        if not enabled:
            self._warn_if_index_dirty()
        self.refresh_status()

    # files nest under their changelist header (only shown with >1 changelist),
    # so the leading ●/◐ file mark aligns under the header name
    _FILE_INDENT = "  "

    def _row_text(self, change: WorkingChange) -> Text:
        text = render_change(
            change,
            change.path in self._selected,
            self.app.current_theme,
            partial=bool(self._hunk_marks.get(change.path)),
        )
        if len(self._state.changelists) > 1:  # indent to show files inside a bucket
            nested = Text(self._FILE_INDENT)
            nested.append_text(text)
            return nested
        return text

    def _change_for(self, path: str) -> WorkingChange | None:
        return next((c for c in self._changes if c.path == path), None)

    def _group_paths(self, name: str) -> list[str]:
        """Paths of currently-changed files that fall into a changelist."""
        return [c.path for c in self._changes if self._state.list_of(c.path) == name]

    def _header_text(self, name: str, group_paths: list[str]) -> Text:
        """A changelist header row. A leading ▾ chevron (not the file ●/◐ mark)
        marks it as a container, the group's marked-count shows as ``marked/total``
        (so the file mark can't be confused for it), and the active bucket carries
        an (active) tag. Files nest under it via ``_row_text``'s indent."""
        primary = theme.primary_style(self.app.current_theme)
        total = len(group_paths)
        marked = sum(1 for path in group_paths if path in self._selected)
        text = Text("▾ ", style=primary)
        text.append(name, style="bold")
        text.append(f"  {marked}/{total}", style="dim")
        if name == self._state.active_changelist:
            text.append("  (active)", style=primary)
        return text

    def _render_rows(self) -> None:
        """Repaint every existing row in place (theme change) without rebuilding."""
        table = self.query_one(DataTable)
        for kind, value in self._rows:
            if kind == "sheader":
                table.update_cell(
                    self._SECTION_PREFIX + value, "file", self._section_header_text(value)
                )
            elif kind == "sfile":
                section, path = self._decode_sfile(value)
                change = self._staging_for(path)
                if change is not None:
                    table.update_cell(value, "file", self._srow_text(change, section))
            elif kind == "header":
                table.update_cell(
                    self._HEADER_PREFIX + value, "file",
                    self._header_text(value, self._group_paths(value)),
                )
            else:
                change = self._change_for(value)
                if change is not None:
                    table.update_cell(value, "file", self._row_text(change))

    def _compute_rows(self) -> list[tuple[str, str]]:
        """The display order. With a single changelist there is nothing to
        group, so the list is just the files — identical to the pre-changelist
        layout, and empty when there are no changes. With more than one, each
        bucket gets a header above its files, and the headers stay visible even
        with no changes so the user can still see and manage their changelists
        (JetBrains keeps the changelist nodes on screen when empty)."""
        if len(self._state.changelists) <= 1:
            return [("file", change.path) for change in self._changes]
        rows: list[tuple[str, str]] = []
        for name, group_paths in self._state.grouped([c.path for c in self._changes]):
            rows.append(("header", name))
            rows.extend(("file", path) for path in group_paths)
        return rows

    def _row_at(self, index: int) -> tuple[str, str] | None:
        return self._rows[index] if 0 <= index < len(self._rows) else None

    def _cursor_row(self) -> tuple[str, str] | None:
        return self._row_at(self.query_one(DataTable).cursor_row)

    def _current_row_key(self) -> str | None:
        """The DataTable row key under the cursor, so a rebuild can restore it."""
        row = self._cursor_row()
        if row is None:
            return None
        kind, value = row
        if kind == "header":
            return self._HEADER_PREFIX + value
        if kind == "sheader":
            return self._SECTION_PREFIX + value
        return value  # file / sfile rows: the value is the key

    def _render_table(self, target_key: str | None = None) -> None:
        """Rebuild the DataTable from the current changes + changelist state,
        keeping (or retargeting) the cursor and reloading the diff panel."""
        table = self.query_one(DataTable)
        if target_key is None:
            target_key = self._current_row_key()
        self._rows = self._compute_rows()
        table.clear()
        for kind, value in self._rows:
            if kind == "header":
                table.add_row(
                    self._header_text(value, self._group_paths(value)),
                    key=self._HEADER_PREFIX + value,
                )
            else:
                table.add_row(self._row_text(self._change_for(value)), key=value)
        # no file changes -> clear the diff panel, even when changelist headers
        # remain on screen (the cursor then lands on a header, not a file)
        if not self._changes:
            self.post_message(self.Emptied())
        if not self._rows:
            self.screen.refresh_bindings()  # every file key gates off with the list empty
            return
        try:
            index = table.get_row_index(target_key)
        except Exception:
            index = 0
        table.move_cursor(row=index, animate=False)
        kind, value = self._rows[index]
        # explicit post: RowHighlighted won't fire if the index is unchanged,
        # but the file's diff content may have — the diff panel must reload
        if kind == "file":
            self.post_message(self.FileSelected(self._change_for(value)))
        # statuses/marks may have changed under an unmoved cursor
        self.screen.refresh_bindings()

    def _refresh_header_for(self, path: str) -> None:
        """Repaint the header of a path's changelist so its group mark reflects a
        just-toggled file (only when headers are shown)."""
        if len(self._state.changelists) <= 1:
            return
        name = self._state.list_of(path)
        try:
            self.query_one(DataTable).update_cell(
                self._HEADER_PREFIX + name, "file",
                self._header_text(name, self._group_paths(name)),
            )
        except Exception:
            pass  # header gone mid-teardown

    # ---- staging mode (Step 12): Staged / Unstaged / Untracked sections ------

    def _staging_for(self, path: str) -> StagingChange | None:
        return next((c for c in self._staging if c.path == path), None)

    def _decode_sfile(self, value: str) -> tuple[str, str]:
        """A staging file row key encodes ``section<sep>path`` (see the row-key
        constants) — split it back into (section, path)."""
        section, _, path = value.partition(self._SFILE_SEP)
        return section, path

    def _section_changes(self, section: str) -> list[StagingChange]:
        """The staging changes belonging in one section. A conflicted file lives
        only in Unstaged (its resolution is the conflict lifecycle's job), so it
        is excluded from Staged even though its index side is non-``.``."""
        if section == "Staged":
            return [c for c in self._staging if c.is_staged and not c.is_conflicted]
        if section == "Unstaged":
            return [c for c in self._staging if c.is_unstaged]
        return [c for c in self._staging if c.is_untracked]

    def _section_header_text(self, section: str) -> Text:
        primary = theme.primary_style(self.app.current_theme)
        count = len(self._section_changes(section))
        text = Text("▾ ", style=primary)
        text.append(section, style="bold")
        text.append(f"  {count}", style="dim")
        return text

    def _side_status(self, change: StagingChange, section: str) -> str:
        if section == "Untracked":
            return "?"
        return change.index_status if section == "Staged" else change.worktree_status

    def _srow_text(self, change: StagingChange, section: str) -> Text:
        """A staging file row: no ●/◐ mark (the index *is* the selection), the
        name tinted by its side-specific status, indented under its section."""
        wc = WorkingChange(
            status=self._side_status(change, section),
            path=change.path,
            old_path=change.old_path,
        )
        text = Text(self._FILE_INDENT)
        text.append_text(render_change(wc, False, self.app.current_theme, partial=False))
        return text

    def _compute_staging_rows(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        for section in self._SECTIONS:
            files = self._section_changes(section)
            if not files:
                continue  # only non-empty sections get a header
            rows.append(("sheader", section))
            rows.extend(("sfile", section + self._SFILE_SEP + c.path) for c in files)
        return rows

    def _cursor_section(self) -> str | None:
        row = self._cursor_row()
        if row is None:
            return None
        if row[0] == "sheader":
            return row[1]
        if row[0] == "sfile":
            return self._decode_sfile(row[1])[0]
        return None

    def _cursor_staging_change(self) -> StagingChange | None:
        row = self._cursor_row()
        if row is None or row[0] != "sfile":
            return None
        return self._staging_for(self._decode_sfile(row[1])[1])

    def _staging_cursor_as_change(self) -> WorkingChange | None:
        """The cursor's staging file as a WorkingChange with its side-specific
        status, so the classic file-action machinery (history, open, resolve,
        rollback, track/ignore/delete via ``_targets``) works unchanged."""
        change = self._cursor_staging_change()
        if change is None:
            return None
        section = self._cursor_section()
        return WorkingChange(
            status=self._side_status(change, section or "Unstaged"),
            path=change.path,
            old_path=change.old_path,
        )

    def _post_staging_file(self, section: str, path: str) -> None:
        change = self._staging_for(path)
        if change is None:
            return
        self.post_message(
            self.FileSelected(
                WorkingChange(
                    status=self._side_status(change, section),
                    path=path,
                    old_path=change.old_path,
                ),
                staged=section == "Staged",
            )
        )

    def _render_staging_table(self, target_key: str | None = None) -> None:
        table = self.query_one(DataTable)
        if target_key is None:
            target_key = self._current_row_key()
        self._rows = self._compute_staging_rows()
        table.clear()
        for kind, value in self._rows:
            if kind == "sheader":
                table.add_row(self._section_header_text(value), key=self._SECTION_PREFIX + value)
            else:
                section, path = self._decode_sfile(value)
                change = self._staging_for(path)
                table.add_row(self._srow_text(change, section), key=value)
        if not self._staging:
            self.post_message(self.Emptied())
        if not self._rows:
            self.screen.refresh_bindings()
            return
        try:
            index = table.get_row_index(target_key)
        except Exception:
            index = 0
        table.move_cursor(row=index, animate=False)
        kind, value = self._rows[index]
        if kind == "sfile":
            section, path = self._decode_sfile(value)
            self._post_staging_file(section, path)
        self.screen.refresh_bindings()

    def _apply_staging_status(self, staging: list[StagingChange]) -> None:
        commit_panel = self.query_one(CommitPanel)
        # the commit section shows once something is staged (Commit takes the
        # staged set); the legend shows whenever there is any change
        commit_panel.display = any(c.is_staged and not c.is_conflicted for c in staging)
        commit_panel.refresh_ai_gate()
        self.query_one("#changes-legend", Static).display = bool(staging)
        if self._loaded and staging == self._staging:
            return
        self._loaded = True
        previous_key = self._current_row_key()
        self._staging = staging
        self._render_staging_table(previous_key)

    # ---- unified helpers (both modes) ----------------------------------------

    def has_changes(self) -> bool:
        return bool(self._changes) or bool(self._staging)

    def all_changes(self) -> list[WorkingChange]:
        """Every change as a combined WorkingChange — the classic list as-is, or
        the staging split collapsed (index side winning) — for AI drafting and
        stashing, which are side-agnostic."""
        if not self._staging_mode:
            return list(self._changes)
        result: list[WorkingChange] = []
        for c in self._staging:
            if c.is_untracked:
                status = "?"
            elif c.index_status != ".":
                status = c.index_status
            else:
                status = c.worktree_status
            result.append(WorkingChange(status=status, path=c.path, old_path=c.old_path))
        return result

    @work(exclusive=True)
    async def refresh_status(self) -> None:
        try:
            if self._staging_mode:
                staging = await self.git.staging_status()
            else:
                changes = await self.git.status()
            branch = await self.git.current_branch()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git status")
            return
        count = len(staging) if self._staging_mode else len(changes)
        self.border_title = f"Changes — {count} file{'s' if count != 1 else ''}"
        # posted before the no-change early return: an external checkout can
        # move HEAD without touching the status, and the branch must still update
        self.post_message(self.BranchLoaded(branch))
        try:
            if self._staging_mode:
                self._apply_staging_status(staging)
            else:
                self._apply_status(changes)
        except NoMatches:
            return  # app teardown can prune children while git runs; any may be gone

    def _apply_status(self, changes: list[WorkingChange]) -> None:
        # the commit section and legend only show when there is something to
        # commit; the AI-draft button can appear later (health check finishes
        # after mount)
        commit_panel = self.query_one(CommitPanel)
        commit_panel.display = bool(changes)
        commit_panel.refresh_ai_gate()
        self.query_one("#changes-legend", Static).display = bool(changes)
        if self._loaded and changes == self._changes:
            return  # nothing moved; don't disturb cursor or diff panel
        self._loaded = True
        previous_key = self._current_row_key()
        old_status = {change.path: change.status for change in self._changes}
        new_status = {change.path: change.status for change in changes}
        self._changes = changes
        # tracked changes are marked by default (JetBrains-style checkboxes);
        # untracked files stay unmarked unless the user explicitly marks them,
        # and explicit unmarks survive refreshes
        self._unmarked &= new_status.keys()
        self._selected = {
            change.path
            for change in changes
            if change.status != "?" and change.path not in self._unmarked
        } | (self._selected & {change.path for change in changes if change.status == "?"})
        # drop partial hunk selections whose file left the list or changed
        # status — a stale selection must never silently commit the wrong hunk
        # (commit_hunks' apply failure is the final backstop)
        self._hunk_marks = {
            path: hunks
            for path, hunks in self._hunk_marks.items()
            if path in new_status and new_status[path] == old_status.get(path)
        }
        # a file that left the working tree keeps no stale changelist membership
        if self._state.prune(set(new_status)):
            self._state.save(self.git.repo_path)
        self._render_table(previous_key)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        row = self._row_at(event.cursor_row)
        if row is not None:
            if row[0] == "file":
                change = self._change_for(row[1])
                if change is not None:
                    self.post_message(self.FileSelected(change))
            elif row[0] == "sfile":
                section, path = self._decode_sfile(row[1])
                self._post_staging_file(section, path)
        # the footer keys are gated on the highlighted row (check_action below),
        # and gates only re-evaluate on an explicit refresh
        self.screen.refresh_bindings()

    def _selected_change(self) -> WorkingChange | None:
        if self._staging_mode:
            return self._staging_cursor_as_change()
        row = self._cursor_row()
        return self._change_for(row[1]) if row is not None and row[0] == "file" else None

    def _selected_changelist(self) -> str | None:
        row = self._cursor_row()
        return row[1] if row is not None and row[0] == "header" else None

    def action_file_history(self) -> None:
        from grove.widgets.history_screen import FileHistoryScreen

        change = self._selected_change()
        if change is not None and change.status != "?":  # untracked files have no history
            self.app.push_screen(FileHistoryScreen(self.git, change.path))

    def action_open_in_explorer(self) -> None:
        change = self._selected_change()
        if change is None:
            return
        target = self.git.repo_path / change.path
        if not target.is_file():  # a deleted change has nothing on disk to open
            self.notify(f"{change.path} is not in the working tree", timeout=3)
            return
        self.app.open_in_explorer(target)

    # ---- conflict resolution (per-file; sanctioned, restricted to U paths) ---

    def action_resolve_conflict(self) -> None:
        from grove.widgets.resolve_modal import ResolveModal

        change = self._selected_change()
        if change is None or change.status != "U":
            return
        path = change.path
        self.app.push_screen(ResolveModal(path), lambda choice: self._on_resolve(path, choice))

    def _on_resolve(self, path: str, choice: str | None) -> None:
        if choice is None:
            return
        if choice == "edit":  # open the file to fix the markers by hand
            target = self.git.repo_path / path
            if target.is_file():
                self.app.open_in_explorer(target)
            return
        self._resolve(path, choice)

    @work(exclusive=True, group="file-mutate")
    async def _resolve(self, path: str, choice: str) -> None:
        actions = {
            "ours": (self.git.resolve_ours, "Accepted our version of"),
            "theirs": (self.git.resolve_theirs, "Accepted their version of"),
            "mark": (self.git.mark_resolved, "Marked resolved:"),
        }
        method, done = actions[choice]
        try:
            await method([path])
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="resolve")
            return
        self.notify(f"{done} {path}", timeout=3)
        self.refresh_status()
        # the conflict count changed — the pending-operation banner must recount
        self.post_message(self.ConflictResolved())

    # ---- changelists (local-only grouping; no git mutation) ------------------

    def _save_state(self) -> None:
        self._state.save(self.git.repo_path)

    def action_new_changelist(self) -> None:
        from grove.widgets.file_name_modal import FileNameModal

        if not self._changes:
            return
        self.app.push_screen(
            FileNameModal(
                "New changelist name:", title="New changelist",
                placeholder="Changelist name",
            ),
            self._on_new_changelist,
        )

    def _on_new_changelist(self, name: str | None) -> None:
        if not name:
            return
        if not self._state.create(name):
            self.notify(f"Changelist {name!r} already exists", timeout=3)
            return
        self._save_state()
        self._render_table(self._HEADER_PREFIX + name)

    def action_rename_changelist(self) -> None:
        from grove.widgets.file_name_modal import FileNameModal

        name = self._selected_changelist()
        if name is None:
            return
        self.app.push_screen(
            FileNameModal(
                f"Rename changelist {name!r}:", initial=name,
                title="Rename changelist", placeholder="Changelist name",
            ),
            lambda new: self._on_rename_changelist(name, new),
        )

    def _on_rename_changelist(self, old: str, new: str | None) -> None:
        if not new or new == old:
            return
        if not self._state.rename(old, new):
            self.notify(f"Changelist {new!r} already exists", timeout=3)
            return
        self._save_state()
        self._render_table(self._HEADER_PREFIX + new)

    def action_set_active_changelist(self) -> None:
        name = self._selected_changelist()
        if name is None or name == self._state.active_changelist:
            return
        # pin existing files to the current active bucket first, so switching
        # active doesn't sweep every unassigned file into the new one — only
        # changes that appear afterwards follow the newly-active bucket
        self._state.pin_all([c.path for c in self._changes])
        if self._state.set_active(name):
            self._save_state()
            self._render_table(self._HEADER_PREFIX + name)

    def _delete_changelist(self, name: str) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        def do_delete() -> None:
            if self._state.delete(name):
                self._save_state()
                self._render_table()

        group_paths = self._group_paths(name)
        if not group_paths:  # empty bucket: nothing to move, no confirmation
            do_delete()
            return
        count = len(group_paths)
        self.app.push_screen(
            ConfirmModal(
                f"Delete changelist {name!r}? Its {count} file"
                f"{'s' if count != 1 else ''} move to the active changelist "
                "(the files themselves are untouched).",
                title="Delete changelist",
            ),
            lambda ok: do_delete() if ok else None,
        )

    def action_move_to_changelist(self) -> None:
        from grove.widgets.changelist_modal import ChangelistPickerModal

        change = self._selected_change()
        if change is None:
            return
        path = change.path
        self.app.push_screen(
            ChangelistPickerModal(list(self._state.changelists), self._state.list_of(path)),
            lambda choice: self._on_move(path, choice),
        )

    def _on_move(self, path: str, choice: str | None) -> None:
        from grove.widgets.changelist_modal import ChangelistPickerModal
        from grove.widgets.file_name_modal import FileNameModal

        if choice is None:
            return
        if choice == ChangelistPickerModal.NEW:
            self.app.push_screen(
                FileNameModal(
                    "New changelist name:", title="New changelist",
                    placeholder="Changelist name",
                ),
                lambda name: self._on_move_new(path, name),
            )
            return
        if self._state.assign(path, choice):
            self._save_state()
            self._render_table(path)  # keep the cursor on the moved file

    def _on_move_new(self, path: str, name: str | None) -> None:
        if not name:
            return
        self._state.create(name)  # a no-op if it already exists
        self._state.assign(path, name)
        self._save_state()
        self._render_table(path)

    def action_toggle_select(self) -> None:
        if self._staging_mode:
            self._staging_toggle()
            return
        row = self._cursor_row()
        if row is None:
            return
        if row[0] == "header":  # mark/unmark the whole changelist
            self._toggle_group(row[1])
            return
        change = self._change_for(row[1])
        if change is None:
            return
        # a whole-file toggle overrides any partial hunk selection
        self._hunk_marks.pop(change.path, None)
        if change.path in self._selected:
            self._selected.discard(change.path)
            self._unmarked.add(change.path)
        else:
            self._selected.add(change.path)
            self._unmarked.discard(change.path)
        table = self.query_one(DataTable)
        table.update_cell(change.path, "file", self._row_text(change))
        self._refresh_header_for(change.path)  # the group mark follows the file
        if table.cursor_row < table.row_count - 1:  # advance for fast marking
            table.move_cursor(row=table.cursor_row + 1, animate=False)
        # marks feed the status gates too (an action targets marked files first)
        self.screen.refresh_bindings()

    def _toggle_group(self, name: str) -> None:
        """Mark the whole changelist if any file is unmarked, else unmark it —
        a whole-group toggle overrides partial hunk selections."""
        group_paths = self._group_paths(name)
        if not group_paths:
            return
        mark = not all(path in self._selected for path in group_paths)
        table = self.query_one(DataTable)
        for path in group_paths:
            self._hunk_marks.pop(path, None)
            if mark:
                self._selected.add(path)
                self._unmarked.discard(path)
            else:
                self._selected.discard(path)
                self._unmarked.add(path)
            change = self._change_for(path)
            if change is not None:
                table.update_cell(path, "file", self._row_text(change))
        table.update_cell(
            self._HEADER_PREFIX + name, "file", self._header_text(name, group_paths)
        )
        self.screen.refresh_bindings()

    # ---- staging mode: stage/unstage (space is the index toggle) -------------

    def _staging_toggle(self) -> None:
        """``space`` in staging mode: stage the file under the cursor (or every
        file in the section, on a header) if it is Unstaged/Untracked, else
        unstage it. The index is the selection — there is no mark model."""
        row = self._cursor_row()
        if row is None:
            return
        if row[0] == "sheader":
            self._stage_section(row[1])
            return
        if row[0] != "sfile":
            return
        section, path = self._decode_sfile(row[1])
        if section == "Staged":
            self._mutate(
                lambda: self.git.unstage_files([path]), f"Unstaged {path}", "git restore"
            )
        else:  # Unstaged or Untracked → stage into the index
            self._mutate(lambda: self.git.stage_files([path]), f"Staged {path}", "git add")

    def _stage_section(self, section: str) -> None:
        paths = [c.path for c in self._section_changes(section)]
        if not paths:
            return
        count = len(paths)
        plural = "s" if count != 1 else ""
        if section == "Staged":
            self._mutate(
                lambda: self.git.unstage_files(paths),
                f"Unstaged {count} file{plural}", "git restore",
            )
        else:
            self._mutate(
                lambda: self.git.stage_files(paths), f"Staged {count} file{plural}", "git add"
            )

    def stage_hunk_at(self, path: str, index: int, staged: bool | None) -> None:
        """Staging mode: move a single hunk across the index immediately
        (JetBrains-style instant stage/unstage), the diff panel's ``space``.
        Viewing the unstaged side (``staged`` False) stages the hunk
        (``stage_hunk``); viewing the staged side unstages it (``unstage_hunk``).
        The working tree is untouched; ``refresh_status`` then re-splits the
        sections and reloads the diff for the remaining side."""
        if not self._staging_mode or staged is None:
            return
        if staged:  # staged side → unstage this hunk back to the worktree side
            self._mutate(
                lambda: self.git.unstage_hunk(path, [index]),
                f"Unstaged a hunk of {path}", "git apply",
            )
        else:  # unstaged side → stage this hunk into the index
            self._mutate(
                lambda: self.git.stage_hunk(path, [index]),
                f"Staged a hunk of {path}", "git apply",
            )

    def hunk_intent(self, path: str) -> tuple[bool, set[int] | None]:
        """The commit intent for a file's diff panel: whether the whole file is
        marked, and its partial hunk selection if any — so the diff panel can
        show the right ● hunk marks when it loads the file."""
        return path in self._selected, self._hunk_marks.get(path)

    def set_hunk_selection(self, path: str, marked: set[int], total: int) -> None:
        """Record the diff panel's hunk toggle. A genuine partial (0 < marked <
        total) keeps the file in the commit as ◐; marking every hunk falls back
        to a whole-file ● (no partial patch needed); unmarking every hunk drops
        the file from the commit — the same as unchecking it in the list."""
        if marked and len(marked) < total:
            self._hunk_marks[path] = set(marked)
            self._selected.add(path)
            self._unmarked.discard(path)
        else:
            self._hunk_marks.pop(path, None)
            if marked:  # all hunks marked → commit the whole file
                self._selected.add(path)
                self._unmarked.discard(path)
            else:  # nothing marked → file out of the commit
                self._selected.discard(path)
                self._unmarked.add(path)
        change = self._change_for(path)
        if change is not None:
            self.query_one(DataTable).update_cell(path, "file", self._row_text(change))
        self._refresh_header_for(path)  # the group mark follows the file
        self.screen.refresh_bindings()

    def _targets(self, statuses: set[str]) -> list[str]:
        """Marked files with an eligible status, else the cursor file if eligible."""
        eligible = {c.path for c in self._changes if c.status in statuses}
        targets = sorted(self._selected & eligible)
        if not targets:
            change = self._selected_change()
            if change is not None and change.status in statuses:
                targets = [change.path]
        return targets

    # footer key → the statuses it can act on, mirroring each action's _targets call
    _ACTION_STATUSES = {
        "track": {"?"},
        "ignore": {"?"},
        "delete": {"?"},
        "untrack": {"A"},
        "rollback": {"M", "D", "T", "R"},
    }

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Only offer keys that would act (JetBrains-style: actions follow the
        selection) — the footer stays short and every key shown actually works.
        The gates depend on the cursor, the marks, and the statuses, so the
        highlight handler, the mark toggle, and the status refresh all call
        refresh_bindings()."""
        focused = self.screen.focused
        if focused is not None and any(
            isinstance(node, CommitPanel) for node in focused.ancestors_with_self
        ):
            return None  # the letters are text in the commit message editor
        if self._staging_mode:
            return self._check_action_staging(action)
        row = self._cursor_row()
        on_header = row is not None and row[0] == "header"
        # changelist keys, gated by the kind of row under the cursor
        if action in ("rename_changelist", "set_active_changelist"):
            return on_header or None
        if action == "new_changelist":
            return bool(self._changes) or None
        if action == "move_to_changelist":
            return (row is not None and row[0] == "file") or None
        if action == "delete" and on_header:  # x deletes the selected changelist
            return True
        statuses = self._ACTION_STATUSES.get(action)
        if statuses is not None:
            # on a header the context is the changelist, not a file — the
            # file-mutation keys would otherwise light up via _targets' marked
            # fallback even with no file under the cursor
            if on_header:
                return None
            return bool(self._targets(statuses)) or None
        if action == "resolve_conflict":
            if on_header:
                return None
            change = self._selected_change()
            return (change is not None and change.status == "U") or None
        if action in ("file_history", "open_in_explorer"):
            change = self._selected_change()
            if change is None:
                return None
            if action == "file_history":  # untracked files have no history
                return change.status != "?" or None
            return change.status != "D" or None  # a deleted file has nothing on disk
        if action in ("toggle_select", "commit", "stash"):
            return bool(self._changes) or None
        return True

    def _check_action_staging(self, action: str) -> bool | None:
        """Footer gating in staging mode: no changelists, and the file keys
        follow the section the cursor is in (Untracked for track/ignore/delete,
        a tracked change for rollback, a conflict for resolve). Unstaging is
        ``space`` on a Staged file, so the classic ``untrack`` key is dropped."""
        if action in (
            "new_changelist", "move_to_changelist", "rename_changelist",
            "set_active_changelist", "untrack",
        ):
            return None
        if action == "toggle_select":  # space stages/unstages any row
            return bool(self._staging) or None
        if action == "stash":
            return bool(self._staging) or None
        if action == "commit":  # commit takes the staged set
            return any(c.is_staged and not c.is_conflicted for c in self._staging) or None
        change = self._cursor_staging_change()
        if change is None:
            return None  # a section header or empty list: no file-scoped key acts
        if action in ("track", "ignore", "delete"):
            return change.is_untracked or None
        if action == "rollback":
            if change.is_untracked or change.is_conflicted:
                return None
            side = self._side_status(change, self._cursor_section() or "Unstaged")
            return side in ("M", "D", "T", "R") or None
        if action == "resolve_conflict":
            return change.is_conflicted or None
        if action == "file_history":
            return (not change.is_untracked) or None
        if action == "open_in_explorer":
            return change.worktree_status != "D" or None  # a deleted file has nothing on disk
        return True

    def action_track(self) -> None:
        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to add", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.track_files(targets),
            f"Added {count} file{'s' if count != 1 else ''} to VCS",
            "git add",
        )

    def action_untrack(self) -> None:
        targets = self._targets({"A"})
        if not targets:
            self.notify("No added files to untrack", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.untrack_files(targets),
            f"Untracked {count} file{'s' if count != 1 else ''}",
            "git restore",
        )

    def action_ignore(self) -> None:
        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to ignore", timeout=2)
            return
        count = len(targets)
        self._mutate(
            lambda: self.git.ignore_files(targets),
            f"Added {count} file{'s' if count != 1 else ''} to .gitignore",
            ".gitignore",
        )

    def action_delete(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        name = self._selected_changelist()
        if name is not None:  # x on a header deletes the changelist, not a file
            self._delete_changelist(name)
            return
        targets = self._targets({"?"})
        if not targets:
            self.notify("No untracked files to delete", timeout=2)
            return
        count = len(targets)

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.delete_files(targets),
                    f"Deleted {count} file{'s' if count != 1 else ''}",
                    "delete",
                )

        listing = "\n".join(targets[:8]) + ("\n…" if count > 8 else "")
        self.app.push_screen(
            ConfirmModal(
                f"Delete {count} untracked file{'s' if count != 1 else ''} from disk?"
                f"\n\n{listing}",
                title="Delete files",
            ),
            on_result,
        )

    def action_rollback(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        targets = self._targets({"M", "D", "T", "R"})
        if not targets:
            self.notify("No changes to roll back", timeout=2)
            return
        count = len(targets)

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.rollback_files(targets),
                    f"Rolled back {count} file{'s' if count != 1 else ''}",
                    "git restore",
                )

        listing = "\n".join(targets[:8]) + ("\n…" if count > 8 else "")
        self.app.push_screen(
            ConfirmModal(
                f"Roll back {count} file{'s' if count != 1 else ''} to HEAD?"
                f"\n\n{listing}\n\nUncommitted changes will be discarded.",
                title="Rollback",
            ),
            on_result,
        )

    @work(exclusive=True, group="file-mutate")
    async def _mutate(self, action: Callable[[], Awaitable[None]], done: str, title: str) -> None:
        try:
            await action()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=title)
            return
        self.notify(done, timeout=3)
        self.refresh_status()

    # statuses commit_changes accepts — everything but conflicted (U)
    COMMITTABLE = {"A", "M", "D", "R", "T", "?"}

    def _commit_targets(self) -> list[str]:
        """Marked committable paths. Tracked changes are marked by default, so
        this is "everything except untracked" until the user adjusts the marks —
        untracked files are only ever committed when explicitly marked."""
        eligible = {c.path for c in self._changes if c.status in self.COMMITTABLE}
        return sorted(self._selected & eligible)

    def action_commit(self) -> None:
        # `c` moves into the commit section; commit itself is the panel's
        # explicit ctrl+s / button press with a non-empty message. In staging
        # mode the section is shown (and this key gated) only once something is
        # staged, so focus the message when there is a staged set.
        if self.query_one(CommitPanel).display:
            self.query_one(CommitPanel).focus_message()

    def on_commit_panel_commit_requested(self, event: CommitPanel.CommitRequested) -> None:
        event.stop()
        if self._staging_mode:
            self._request_staged_commit(event.message, event.push)
            return
        targets = self._commit_targets()
        if not targets:
            self.notify("Nothing to commit — mark files with space", timeout=3)
            return
        message, push = event.message, event.push
        # user-configured pre-commit checks gate the commit (Step 8): all pass →
        # continue; any fail → the modal offers an explicit "commit anyway". The
        # commands are the user's own, run outside GitService entirely.
        checks = self._state.commit_checks
        if checks:
            from grove.widgets.checks_modal import ChecksModal

            self.app.push_screen(
                ChecksModal(checks, self.git.repo_path),
                lambda ok: self._start_commit(targets, message, push=push) if ok else None,
            )
        else:
            self._start_commit(targets, message, push=push)

    def _start_commit(self, targets: list[str], message: str, *, push: bool) -> None:
        # files with a partial hunk selection go through commit_hunks; the rest
        # (whole files, incl. untracked) commit as-is
        selections = {p: sorted(self._hunk_marks[p]) for p in targets if self._hunk_marks.get(p)}
        if selections:
            full_paths = [p for p in targets if p not in selections]
            self._commit_partial(selections, full_paths, message, push=push)
        else:
            self._commit(targets, message, push=push)

    def _staged_paths(self) -> list[str]:
        return [c.path for c in self._staging if c.is_staged and not c.is_conflicted]

    def _request_staged_commit(self, message: str, push: bool) -> None:
        """Commit exactly the staged set (``commit_staged``) — staging mode's
        commit path. Pre-commit checks (Step 8) still gate it, exactly as the
        classic path; the difference is what is committed (the index, not a
        marked file list)."""
        staged = self._staged_paths()
        if not staged:
            self.notify("Nothing staged — stage files with space", timeout=3)
            return
        checks = self._state.commit_checks
        count = len(staged)
        if checks:
            from grove.widgets.checks_modal import ChecksModal

            self.app.push_screen(
                ChecksModal(checks, self.git.repo_path),
                lambda ok: self._commit_staged(message, count, push=push) if ok else None,
            )
        else:
            self._commit_staged(message, count, push=push)

    @work(exclusive=True, group="file-mutate")
    async def _commit_staged(self, message: str, count: int, *, push: bool = False) -> None:
        try:
            await self.git.commit_staged(message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git commit")
            return
        self._after_commit(count, push=push)

    def on_commit_panel_generate_requested(self, event: CommitPanel.GenerateRequested) -> None:
        event.stop()
        if self._staging_mode:  # draft from exactly what a commit would take (the index)
            staged = set(self._staged_paths())
            target_changes = [c for c in self.all_changes() if c.path in staged]
            if not target_changes:
                self.notify("Nothing staged — stage files with space", timeout=3)
                return
            self._generate_message(target_changes)
            return
        targets = set(self._commit_targets())
        target_changes = [c for c in self._changes if c.path in targets]
        if not target_changes:
            self.notify("Nothing to commit — mark files with space", timeout=3)
            return
        self._generate_message(target_changes)

    @work(exclusive=True, group="ai-commit")
    async def _generate_message(self, changes: list[WorkingChange]) -> None:
        from grove.ai import AIError

        progress = self.query_one("#draft-progress", AIProgress)
        token = progress.start("[AI] Generating commit message")
        try:
            diff = await self.git.combined_working_diff(changes)
            message = await self.app.ai.generate_commit_message(diff)
        except (GitError, AIError) as error:
            self.notify(str(error), severity="error", title="AI")
            return
        finally:
            progress.stop(token)
        # drafted only: the user still edits and explicitly commits it
        self.query_one(CommitPanel).set_message(message)

    @work(exclusive=True, group="file-mutate")
    async def _commit(self, paths: list[str], message: str, *, push: bool = False) -> None:
        try:
            await self.git.commit_changes(paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git commit")
            return
        self._after_commit(len(paths), push=push)

    @work(exclusive=True, group="file-mutate")
    async def _commit_partial(
        self,
        selections: dict[str, list[int]],
        full_paths: list[str],
        message: str,
        *,
        push: bool = False,
    ) -> None:
        try:
            await self.git.commit_hunks(selections, full_paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git commit")
            return
        self._after_commit(len(selections) + len(full_paths), push=push)

    def _after_commit(self, count: int, *, push: bool) -> None:
        self.query_one(CommitPanel).clear_message()
        # the committed hunks are gone; any remaining hunks come back fresh on
        # the next status, so a stale partial selection must not linger
        self._hunk_marks.clear()
        self.notify(f"Committed {count} file{'s' if count != 1 else ''}", timeout=3)
        self.refresh_status()
        # a commit moves HEAD — reload the repo-side panes right away instead
        # of waiting for the next auto-refresh poll
        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        for tree in self.app.query(BranchTreePanel):
            tree.load_refs(keep_expanded=True)
        for graph in self.app.query(CommitGraphPanel):
            graph.reload()
        if push:
            # Commit and Push: reuse the branch tree's sanctioned push flow —
            # its ConfirmModal (and the no-upstream publish second confirmation)
            # is still required before anything reaches the remote
            self.app.query_one(BranchTreePanel).action_push()

    def action_stash(self) -> None:
        from grove.widgets.stash_modal import StashModal

        if self._staging_mode:
            # no marks in staging mode — stash all working changes (git stash
            # takes both index and worktree); _stash(None) below does the same
            targets = self.all_changes()
            if not targets:
                self.notify("Nothing to stash", timeout=2)
                return
            count = len(targets)
            summary = f"Stash {count} changed file{'s' if count != 1 else ''}"
            self.app.push_screen(StashModal(summary, changes=targets), self._on_stash_message)
            return
        if not self._changes:
            self.notify("Nothing to stash", timeout=2)
            return
        count = len(self._selected) or len(self._changes)
        scope = "selected" if self._selected else "changed"
        summary = f"Stash {count} {scope} file{'s' if count != 1 else ''}"
        # the files about to be stashed, so the modal's [AI] Generate can diff them
        targets = [c for c in self._changes if not self._selected or c.path in self._selected]
        self.app.push_screen(StashModal(summary, changes=targets), self._on_stash_message)

    def _on_stash_message(self, message: str | None) -> None:
        if message is None:
            return  # cancelled
        self._stash(sorted(self._selected) or None, message or None)

    @work(exclusive=True, group="stash")
    async def _stash(self, paths: list[str] | None, message: str | None) -> None:
        try:
            output = await self.git.stash_push(paths, message)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        if "No local changes" in output:
            self.notify("No local changes to save", timeout=3)
            return
        self._selected.clear()
        count = len(paths) if paths else len(self._staging or self._changes)
        self.notify(f"Stashed {count} file{'s' if count != 1 else ''}", timeout=3)
        self.refresh_status()
        from grove.views.stash_view import StashView

        for view in self.app.query(StashView):
            view.refresh_stashes()
