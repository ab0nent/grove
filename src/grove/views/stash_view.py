"""Stash tab: list of stashes | files of the selected stash.

Unstash lives here: `u` applies the whole stash (or, with the files table
focused, restores just the selected files into the working tree), `p` pops,
`x` deletes the stash after a confirmation modal. When AI is enabled and
healthy, `g` summarizes the selected stash's diff in an ``AISummaryCard``
below the files pane (cached per stash sha, like the commit summary).
"""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static

from grove.git.models import FileChange, StashEntry
from grove.git.service import GitError, GitService
from grove.ui import theme
from grove.widgets.ai_summary_card import AISummaryCard
from grove.widgets.compare_screen import RangeDiffScreen, render_file
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.files_table import FilesTable


class StashView(Horizontal):
    BINDINGS = [
        Binding("u", "unstash", "Unstash",
                tooltip="Apply the stash to the working tree, keeping the stash — "
                "from the files pane, restores only the marked files"),
        Binding("p", "pop", "Pop",
                tooltip="Apply the stash and delete it if it applies cleanly"),
        Binding("x", "drop", "Delete",
                tooltip="Delete the selected stash (asks to confirm)"),
        Binding("space", "toggle_select", "Select",
                tooltip="Mark files to unstash individually with u"),
        Binding("d", "open_diff", "Diff",
                tooltip="Open the selected file's stash diff in a modal"),
        Binding("g", "summarize", "[AI] Summarize",
                tooltip="Summarize the selected stash's changes with AI"),
    ]

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._stashes: list[StashEntry] = []
        self._files: list[FileChange] = []
        self._current: StashEntry | None = None
        self._selected_files: set[str] = set()
        self._summaries: dict[str, str] = {}  # AI stash summaries, cached by sha

    def compose(self) -> ComposeResult:
        stashes: DataTable = DataTable(cursor_type="row", id="stash-list")
        yield stashes
        with Vertical(id="stash-files-side"):
            yield Static(id="stash-files-header")
            yield FilesTable(cursor_type="row", show_header=False, id="stash-files")
            yield AISummaryCard()

    def on_mount(self) -> None:
        table = self.query_one("#stash-list", DataTable)
        table.add_column("Message", key="message")
        table.add_column("Branch", key="branch")
        table.add_column("Date", key="date")
        self.query_one("#stash-files", DataTable).add_column("file", key="file")
        self.refresh_stashes()

    @work(exclusive=True)
    async def refresh_stashes(self) -> None:
        try:
            stashes = await self.git.stashes()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        self._stashes = stashes
        # is_mounted is not enough: app teardown (and any pane reload) can prune
        # a container's children while it stays mounted, so query_one below would
        # raise NoMatches from this worker after git returned. Guard the DOM burst
        # itself — it has no awaits, so one wrapper covers every query in it.
        try:
            table = self.query_one("#stash-list", DataTable)
            table.clear()
            for entry in stashes:
                message = Text(f"{entry.ref}  ", style="#e5c07b")
                message.append(entry.message)
                table.add_row(
                    message,
                    entry.branch or "",
                    entry.authored_at.strftime("%d.%m.%Y, %H:%M"),
                    key=entry.ref,
                )
            if stashes:
                self._current = stashes[0]
                self._show_files(stashes[0])
            else:
                self._current = None
                self._files = []
                self.query_one("#stash-files", DataTable).clear()
                self.query_one("#stash-files-header", Static).update(
                    Text("No stashes", style="dim")
                )
            self.screen.refresh_bindings()  # every key here gates on the selection
        except NoMatches:
            return

    @work(exclusive=True, group="stash-files")
    async def _show_files(self, entry: StashEntry) -> None:
        try:
            files = await self.git.stash_files(entry)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        if self._current is not entry:
            return  # cursor moved on while loading
        self._files = files
        self._selected_files &= {change.path for change in files}
        # guard the DOM burst against teardown/reload pruning children (see
        # refresh_stashes) — is_mounted stays True while the children are gone
        try:
            self._update_files_header()
            table = self.query_one("#stash-files", DataTable)
            table.clear()
            for change in files:
                table.add_row(self._render_row(change), key=change.path)
            self.screen.refresh_bindings()  # space/d gate on the files having landed
        except NoMatches:
            return

    def _update_files_header(self) -> None:
        if self._current is None:
            return
        selected = f", {len(self._selected_files)} selected" if self._selected_files else ""
        self.query_one("#stash-files-header", Static).update(
            f"Files in {self._current.ref} — {len(self._files)}{selected}"
            " (space: select · u: unstash · d: diff)"
        )

    def _render_row(self, change: FileChange) -> Text:
        text = Text(
            "● " if change.path in self._selected_files else "  ",
            style=theme.primary_style(self.app.current_theme),
        )
        text.append_text(render_file(change))
        return text

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "stash-list":
            return
        index = event.cursor_row
        if 0 <= index < len(self._stashes):
            if self._current is not self._stashes[index]:
                self._selected_files.clear()
            self._current = self._stashes[index]
            self._show_files(self._current)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "stash-files":
            return
        event.stop()
        self.action_open_diff()

    def action_open_diff(self) -> None:
        index = self.query_one("#stash-files", FilesTable).cursor_row
        if self._current is None or not (0 <= index < len(self._files)):
            return
        change = self._files[index]
        if change.status == "?":
            # untracked files live on the ^3 parent, not in the stash^..stash range
            self._open_untracked_diff(self._current, change)
            return
        self.app.push_screen(
            RangeDiffScreen(self.git, f"{self._current.ref}^", self._current.ref, change)
        )

    @work(exclusive=True, group="stash-untracked-diff")
    async def _open_untracked_diff(self, entry: StashEntry, change: FileChange) -> None:
        from grove.widgets.diff_screen import CommitDiffScreen

        try:
            commits = await self.git.log(f"{entry.ref}^3", limit=1)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        if commits:  # parentless commit → whole file rendered as added
            self.app.push_screen(CommitDiffScreen(self.git, commits[0], change))

    def action_toggle_select(self) -> None:
        files = self.query_one("#stash-files", FilesTable)
        if not files.has_focus:
            files.focus()  # space from the stash list jumps into the files pane
        row = files.cursor_row
        if not (0 <= row < len(self._files)):
            return
        change = self._files[row]
        self._selected_files.symmetric_difference_update({change.path})
        files.update_cell(change.path, "file", self._render_row(change))
        self._update_files_header()
        if row < len(self._files) - 1:  # advance for fast marking
            files.move_cursor(row=row + 1, animate=False)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Every key here acts on the selected stash (or its files), so all of
        them hide while there is none — refresh_stashes and _show_files call
        refresh_bindings() when the selection or its file list lands."""
        if action == "summarize" and not self.app.ai_available:
            return None  # hide the footer key while AI is off
        if self._current is None:
            return None  # no stashes (or none loaded yet)
        if action in ("toggle_select", "open_diff") and not self._files:
            return None  # the selected stash's files haven't loaded yet
        return True

    def action_summarize(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        if self._current is None:
            return
        cached = self._summaries.get(self._current.sha)
        if cached is not None:
            # already summarized: reopen the card with the cached text, no request
            card = self.query_one(AISummaryCard)
            card.show(card.start(self._card_title(self._current), ""), cached)
            return
        self._summarize(self._current)

    @staticmethod
    def _card_title(entry: StashEntry) -> str:
        return f"{entry.ref} {entry.message}"

    @work(exclusive=True, group="ai-stash-summary")
    async def _summarize(self, entry: StashEntry) -> None:
        from grove.ai import AIError

        card = self.query_one(AISummaryCard)
        token = card.start(self._card_title(entry), "[AI] Summarizing stash")
        try:
            diff = await self.git.stash_diff(entry)
            summary = await self.app.ai.summarize_changes(diff)
        except (GitError, AIError) as error:
            card.cancel(token)
            self.notify(str(error), severity="error", title="AI")
            return
        self._summaries[entry.sha] = summary
        card.show(token, summary)

    def action_unstash(self) -> None:
        if self._current is None:
            return
        files = self.query_one("#stash-files", FilesTable)
        if files.has_focus:
            paths = sorted(self._selected_files)
            if not paths and 0 <= files.cursor_row < len(self._files):
                paths = [self._files[files.cursor_row].path]
            if paths:
                self._restore_files(self._current, paths)
            return
        self._apply(self._current, drop=False)

    def action_pop(self) -> None:
        if self._current is not None:
            self._apply(self._current, drop=True)

    def action_drop(self) -> None:
        if self._current is None:
            return
        entry = self._current

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self._drop(entry)

        self.app.push_screen(
            ConfirmModal(
                f"Delete {entry.ref}?\n{entry.message}\n\n"
                "The stashed changes will be discarded.",
                title="Delete stash",
            ),
            on_result,
        )

    @work(exclusive=True, group="stash-mutate")
    async def _apply(self, entry: StashEntry, drop: bool) -> None:
        try:
            await self.git.stash_apply(entry, drop=drop)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        self.notify(f"{'Popped' if drop else 'Applied'} {entry.ref}", timeout=3)
        self._refresh_after_mutation()

    @work(exclusive=True, group="stash-mutate")
    async def _drop(self, entry: StashEntry) -> None:
        try:
            await self.git.stash_drop(entry)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        self.notify(f"Deleted {entry.ref}", timeout=3)
        self._refresh_after_mutation()

    @work(exclusive=True, group="stash-mutate")
    async def _restore_files(self, entry: StashEntry, paths: list[str]) -> None:
        try:
            await self.git.stash_restore_files(entry, paths)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git stash")
            return
        self._selected_files.clear()
        count = len(paths)
        self.notify(f"Restored {count} file{'s' if count != 1 else ''} from {entry.ref}", timeout=3)
        self._refresh_after_mutation()

    def _refresh_after_mutation(self) -> None:
        self.refresh_stashes()
        from grove.views.changes_view import ChangesView

        for view in self.app.query(ChangesView):
            view.refresh_status()
