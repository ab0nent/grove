"""Explorer tab: the project work tree | open files in editor subtabs.

This is Grove's one general write surface outside the sanctioned git
mutations, and it sits outside the read-only story the same way the
Terminal tab does: what happens here is the user's own edit. Grove never
generates or alters file content itself — a save writes back exactly the
bytes the user typed, file operations (new / rename / delete) run on the
user's explicit prompt or confirmation, and none of it goes through
``GitService``. The results are ordinary working-tree changes that show up
in Local Changes through the auto-refresh poll, where they can be
reviewed, committed, or rolled back like any other local change.

Each open file lives in its own subtab on the editor side, like the IDE's
editor tabs (and like the Terminal tab's sessions — the shared subtab
framework is ``SubTabbedView`` in ``subtabs.py``). A single click in
the tree only moves the cursor — there is no preview; ``enter`` on a
file or a *double* click opens it in its own subtab (an already-open
file just activates its subtab, never a duplicate) and steps into the
editor. While editing, printable keys type into the file (so the app
tab/quit keys are simply characters). Edits save themselves a moment
after typing stops, and any pending save is flushed when leaving the
editor (``escape``), closing a subtab, renaming, or quitting — closing a
subtab can therefore never lose anything, which is why it needs no
confirmation. ``ctrl+s`` still saves immediately, but only out of muscle
memory: auto-save makes it redundant, so it stays off the footer (a
hidden binding). The buffers follow the worktree, too: when a file
changes on disk under a *clean* buffer — a rollback in Local Changes, a
checkout, an edit outside Grove — the open editor reloads it in place
(cursor and scroll kept), while a dirty buffer is the user's pending
edit and always wins. ``ctrl+b`` toggles per-line git blame annotations beside
the code (date, author, commit — the diff panels' ``a``, and JetBrains'
Annotate); the blame itself is an ordinary read-only ``GitService.blame``
of the saved file, refreshed after every save so it tracks the buffer.
``ctrl+r`` cycles a markdown
file's view between the text editor, editor and rendered preview side by
side, and preview alone — the IDE's markdown editor layout control; the
rendered preview follows the buffer (refreshed on each auto-save), and
its links work: web links open in the browser, links to files in the
repository open in their own subtab, anchors scroll the preview.
``ctrl+f`` opens an in-file
find bar (match case toggle, next/previous with a counter, wrapping).
``ctrl+w`` closes the subtab from inside the editor;
from the subtab strip, ``x`` closes
the selected subtab, ``shift+x`` closes all, and ``enter`` steps into the
editor — the ✕ controls above the strip do the same with the mouse. On
the tree, ``n`` creates a file and ``d`` a folder (the name prompt is the
confirmation), ``m`` renames the selected file or directory (prefilled
prompt), and ``x`` deletes the selected file — or empty directory —
behind a ``ConfirmModal``. ``/`` focuses a name filter above the tree
that narrows it to matching files (expanding to show them), and ``f``
opens Find in Files — project-wide text search with match-case and
file-extension filters whose chosen hit opens in an editor subtab at its
line; both searches are plain read-only walks (``explorer_search.py``),
never through ``GitService``.

The tree itself is ``widgets/work_tree.py`` and the editor pane
``widgets/editor_panel.py``; this module is the view that composes them
and owns the file operations, the modals, and the subtab strip.
"""

from __future__ import annotations

from pathlib import Path

from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.css.query import NoMatches
from textual.timer import Timer
from textual.widgets import (
    DirectoryTree,
    Input,
    Static,
    TabbedContent,
    TabPane,
    Tabs,
)
from textual.widgets._tabbed_content import ContentTab
from textual.worker import get_current_worker

from grove.git.service import GitError, GitService
from grove.views.subtabs import SubTabbedView
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.editor_panel import EditorPanel
from grove.widgets.explorer_search import (
    FILTER_LIMIT,
    MAX_FILE_BYTES,
    SEARCH_DEBOUNCE,
    FindInFilesModal,
    SearchHit,
    match_file_names,
)
from grove.widgets.file_name_modal import FileNameModal
from grove.widgets.work_tree import WorkTree

# refuse to open files past this size — a TUI editor is for source files,
# and a runaway buffer would freeze the whole app (Find in Files shares the
# cap, so it never surfaces a hit the editor would then refuse)
_MAX_FILE_BYTES = MAX_FILE_BYTES


class _EditorTab(ContentTab):
    """A subtab whose label's ✕ closes it without activating it first.

    A click on any tab normally posts ``Tab.Clicked`` (activation) *before*
    the label's link action runs — Textual dispatches every MRO class's
    ``_on_click``, most-derived first — so a plain ``@click`` ✕ would flash
    a background tab active and, worse, race the removal: ``Tabs`` crashes
    activating a tab the close already removed. This handler runs first, and
    for a click on the ✕ (recognized by the label link's ``@click`` style
    meta) it swallows the event — ``prevent_default`` stops the dispatch walk
    before ``Tab`` and ``Widget`` ever see it — and runs the close action
    itself. Clicks anywhere else on the label fall through untouched.

    ``TabbedContent.add_pane`` hard-codes plain ``ContentTab`` with no
    factory to override, so ``_add_editor`` swaps the fresh tab's
    ``__class__`` to this one (same instance layout — no added state)."""

    async def _on_click(self, event: events.Click) -> None:
        action = event.style.meta.get("@click")
        if action:
            event.prevent_default()
            event.stop()
            await self.app.run_action(action, default_namespace=self)


class _TabControls(Static):
    """The mouse controls for the editor subtabs — sits over the right end
    of the subtab strip. The unqualified link actions resolve against this
    widget itself (same pattern as the summary cards' ✕ and the quit corner),
    so the handlers live here and walk up to the view."""

    def __init__(self) -> None:
        super().__init__(
            "[@click=locate]⌖ locate[/]  "
            "[@click=close_tab]✕ close[/]  [@click=close_all]✕✕ close all[/] ",
            id="editor-tab-controls",
        )
        self.tooltip = (
            "Locate selects the active file in the project tree; close "
            "closes the active editor tab, or all of them — any pending "
            "edit is saved first, so nothing is lost"
        )

    def action_locate(self) -> None:
        self.query_ancestor(ExplorerView).locate_active()

    def action_close_tab(self) -> None:
        self.query_ancestor(ExplorerView).close_active()

    def action_close_all(self) -> None:
        self.query_ancestor(ExplorerView).close_all()


class ExplorerView(SubTabbedView, Horizontal):
    TABS_ID = "editor-tabs"
    PLACEHOLDER_ID = "editor-placeholder"
    PANE_PREFIX = "edit-"

    BINDINGS = [
        # active only while the subtab strip has focus (see check_action), so
        # they never collide with the tree's x (delete) and n (new file)
        Binding("x", "close_tab", "Close tab",
                tooltip="Close the selected editor tab, saving any pending "
                "edit first"),
        # bound as the capital letter: Textual delivers shift+letter as "X",
        # so a "shift+x" binding would never fire (see gotchas in CLAUDE.md)
        Binding("X", "close_all_tabs", "Close all", key_display="shift+x",
                tooltip="Close all editor tabs, saving any pending edits first"),
        Binding("l", "locate_file", "Locate",
                tooltip="Select the active editor's file in the project tree, "
                "expanding folders as needed"),
        Binding("enter", "focus_editor", "To editor",
                tooltip="Move focus from the editor tab strip into the "
                "selected file's editor"),
    ]

    def __init__(self, repo_path: Path, git: GitService) -> None:
        super().__init__()
        self.repo_path = repo_path
        # read-only use only: status() colors the tree's file names, and the
        # editors' change markers ride the same refresh — the Explorer's
        # writes stay plain file operations, never through GitService
        self.git = git
        self._opening: set[Path] = set()  # files mid-mount (guards double-open)
        self._filter_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="explorer-panel"):
            yield Static("Project", id="explorer-title")
            yield Input(
                placeholder="Filter files by name",
                id="tree-filter",
                tooltip="Show only files whose name contains this text "
                "(case-insensitive) — the tree expands to the matches; "
                "esc clears the filter, enter moves into the tree",
            )
            tree = WorkTree(self.repo_path, id="explorer-tree")
            # no tooltip, same as the TextAreas and the terminal: the pointer
            # lives on this surface while browsing, so a tooltip keeps popping
            # over the entries; the footer keys explain the actions instead
            yield tree
        with Vertical(id="editor-side"):
            yield _TabControls()
            placeholder = Static(
                "No file open — double-click one in the tree.", id="editor-placeholder"
            )
            placeholder.tooltip = (
                "The editor is empty — double-click a file in the work tree on "
                "the left (or press enter on it) to open it"
            )
            yield placeholder
            yield TabbedContent(id="editor-tabs")

    # ---- opening files ---------------------------------------------------------------

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        self.select_path(event.path, click_chain=self.query_one(WorkTree).consume_click())

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        # a directory click must not leak its flag into the next keyboard enter
        self.query_one(WorkTree).consume_click()

    def select_path(self, path: Path, *, click_chain: int = 0) -> None:
        """Tree selection. A single click only moves the tree cursor — no
        preview; keyboard enter or a double click opens the file and steps
        into the editor."""
        if click_chain == 1:
            return
        self.open_path(path)

    def open_path(self, path: Path, *,
                  location: tuple[int, int, int] | None = None) -> None:
        """Open a file in a subtab and step into its editor — an already-open
        file just activates its existing subtab instead of opening twice.
        *location* (a 1-based line with a 0-based column span, from Find in
        Files) selects that occurrence once the editor is up."""
        # every open route (tree, Open in Explorer, Find in Files, markdown
        # preview links) funnels through here, so this is the one containment
        # check: nothing under .git and nothing resolving outside the work
        # tree (a symlink out of the repo) may reach an editor, whose
        # auto-save would otherwise write it back
        if not self._inside_work_tree(path.resolve()):
            self.notify(f"{self._display(path)} is outside the repository work tree",
                        severity="warning", title="Explorer")
            return
        editor = self._editor_for(path)
        if editor is not None:
            self._activate(editor)
            if location is not None:
                editor.goto(*location)
            return
        if path in self._opening:
            return  # a repeated open racing the first subtab's mount
        text = self._read(path)
        if text is None:
            return
        self._opening.add(path)
        self._add_editor(path, text, location)

    def _read(self, path: Path) -> str | None:
        """Read a file for editing; None (with a notification) for binary,
        non-UTF-8, oversized, or unreadable files."""
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                self.notify(f"{path.name} is too large to edit here (over 1 MB)",
                            severity="warning", title="Explorer")
                return None
            return path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            self.notify(f"{path.name} is not a UTF-8 text file",
                        severity="warning", title="Explorer")
            return None
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return None

    @work
    async def _add_editor(self, path: Path, text: str,
                          location: tuple[int, int, int] | None = None) -> None:
        try:
            pane_id = self._next_pane_id()
            editor = EditorPanel(path, text)
            pane = TabPane(self._tab_label(pane_id, path.name, dirty=False),
                           editor, id=pane_id)
            tabs = self._tabs
            await tabs.add_pane(pane)
            # give the label's ✕ its close-without-activating behavior —
            # see _EditorTab for why this is a class swap
            tabs.get_tab(pane_id).__class__ = _EditorTab
            self._refresh_tab_label(editor)  # sets the tab's tooltip too
            self._update_placeholder()
            tabs.active = pane.id
            editor.focus_editor()
            if location is not None:
                editor.goto(*location)
        finally:
            self._opening.discard(path)

    def _activate(self, editor: EditorPanel) -> None:
        # stepping into the editor also sidesteps the hidden-pane focus-flip
        # gotcha: focus never lingers in a subtab that just got hidden
        pane = editor.query_ancestor(TabPane)
        if pane is None or not pane.id:
            return
        self._tabs.active = pane.id
        editor.focus_editor()

    # ---- closing subtabs ---------------------------------------------------------------

    def action_close_tab(self) -> None:
        self.close_active()

    def action_close_all_tabs(self) -> None:
        self.close_all()

    def close_active(self) -> None:
        editor = self.active_editor
        if editor is not None:
            self.close_editor(editor)

    def close_editor(self, editor: EditorPanel) -> None:
        if not editor.flush():
            return  # the pending save failed; don't drop the buffer on the floor
        pane = editor.query_ancestor(TabPane)
        if pane is not None and pane.id:
            self._remove_panes([pane.id])

    def close_pane(self, pane_id: str) -> None:
        """Close one subtab by pane id — the ✕ on the subtab's own label,
        routed here through ``GroveApp.action_close_editor_tab``."""
        try:
            editor = self._tabs.get_pane(pane_id).query_one(EditorPanel)
        except (ValueError, NoMatches):
            return  # already closing (a second click racing the removal)
        if not editor.flush():
            return  # the pending save failed; don't drop the buffer on the floor
        self._remove_panes([pane_id])

    def close_all(self) -> None:
        editors = list(self.query(EditorPanel))
        if not all([editor.flush() for editor in editors]):  # flush every one
            return
        pane_ids = [pane.id for pane in self.query("#editor-tabs TabPane") if pane.id]
        self._remove_panes(pane_ids)

    def _update_placeholder(self) -> bool:
        has_panes = super()._update_placeholder()
        self.query_one(_TabControls).display = has_panes
        return has_panes

    # ---- wiring -------------------------------------------------------------------------

    @property
    def active_editor(self) -> EditorPanel | None:
        pane = self._active_pane()
        if pane is None:
            return None
        try:
            return pane.query_one(EditorPanel)
        except NoMatches:
            return None

    def _editor_for(self, path: Path) -> EditorPanel | None:
        for editor in self.query(EditorPanel):
            if editor.path == path:
                return editor
        return None

    def flush_all(self) -> bool:
        """Save every subtab's pending edit; True when all buffers are clean."""
        return all([editor.flush() for editor in self.query(EditorPanel)])

    def on_editor_panel_dirty_changed(self, event: EditorPanel.DirtyChanged) -> None:
        event.stop()
        self._refresh_tab_label(event.editor)

    def _tab_label(self, pane_id: str, name: str, dirty: bool) -> Content:
        """The subtab's label: file name, dirty dot, and the per-tab ✕ close
        control. The ✕ is a link action, and it must be app-qualified: an
        unqualified link action resolves against the widget rendering it —
        here Textual's internal ContentTab, which takes no custom actions —
        so it routes through ``GroveApp.action_close_editor_tab`` instead.
        The name goes in as a template variable, never parsed as markup, so
        a bracket in a file name can't break the label."""
        return Content.from_markup(
            f"$name{' ●' if dirty else ''}"
            f" [dim][@click=app.close_editor_tab({pane_id!r})]✕[/][/]",
            name=name,
        )

    def _refresh_tab_label(self, editor: EditorPanel) -> None:
        pane = editor.query_ancestor(TabPane)
        if pane is None or not pane.id:
            return
        try:
            tab = self._tabs.get_tab(pane.id)
        except (ValueError, NoMatches):
            return  # the subtab closed while the message was in flight
        tab.label = self._tab_label(pane.id, editor.path.name, editor.dirty)
        tab.tooltip = (
            f"{self._display(editor.path)} — the ✕ closes this tab; a pending "
            "edit is saved first, so nothing is lost"
        )

    def action_focus_editor(self) -> None:
        editor = self.active_editor
        if editor is not None:
            editor.focus_editor()

    def action_locate_file(self) -> None:
        self.locate_active()

    def locate_active(self) -> None:
        """Select the active editor's file in the work tree — the ⌖ locate
        control and the strip's l key, like the IDE's Select Opened File."""
        editor = self.active_editor
        if editor is not None:
            self.query_one(WorkTree).reveal(editor.path)

    def refresh_tree(self) -> None:
        """Reload the work tree with fresh VCS statuses (expansion is
        preserved); clean editor buffers follow files that changed on disk,
        while a dirty buffer — a pending edit — is left alone."""
        self._refresh_tree()

    @work(exclusive=True, group="tree-refresh")
    async def _refresh_tree(self) -> None:
        tree = self.query_one(WorkTree)
        try:
            changes = await self.git.status()
        except GitError:
            pass  # keep the last statuses; the reload below still runs
        else:
            # file names in the tree carry the Local Changes legend's colors
            tree.set_vcs_statuses(
                {self.repo_path / change.path: change.status for change in changes}
            )
        tree.reload()
        if tree.filter_active:
            # a reload collapses lazily-loaded levels — re-show the matches
            tree.expand_matches()
        # the same worktree change can rewrite an open file (a rollback in
        # Local Changes, a checkout, an outside edit) or move its diff vs
        # HEAD (a commit clears markers without the file moving) — each
        # editor reloads a clean buffer from disk and recomputes its markers
        for editor in self.query(EditorPanel):
            editor.sync_with_disk()

    def focus_tree(self) -> None:
        self.query_one(WorkTree).focus()

    def focus_pane(self) -> None:
        """Focus the active subtab's editor when one is open, else the tree —
        mirrors how the Terminal tab drops straight back into the shell."""
        editor = self.active_editor
        if editor is not None:
            editor.focus_editor()
        else:
            self.focus_tree()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("close_tab", "close_all_tabs", "locate_file", "focus_editor"):
            # these keys belong to the subtab strip: elsewhere x/n mean
            # delete/new-file on the tree, and enter selects a tree node
            focused = self.screen.focused
            if not isinstance(focused, Tabs) or focused not in self.query("Tabs"):
                return None
            return True if self.active_editor is not None else None
        return True

    # ---- search (tree name filter + find in files) -----------------------------------

    def focus_filter(self) -> None:
        self.query_one("#tree-filter", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "tree-filter":
            return  # e.g. a find bar's input, which stops its own events
        event.stop()
        # debounce like the log search: filter after the last keystroke
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(SEARCH_DEBOUNCE, self._kick_filter)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "tree-filter":
            return
        event.stop()
        if self._filter_timer is not None:  # apply a pending edit right away
            self._filter_timer.stop()
            self._kick_filter()
        self.focus_tree()

    def on_key(self, event) -> None:
        # escape in the filter input: clear the filter first, then (or when
        # already empty) return to the tree — the log search's pattern; both
        # claim the key from the app's quit binding
        filter_input = self.query_one("#tree-filter", Input)
        if event.key == "escape" and filter_input.has_focus:
            event.stop()
            event.prevent_default()
            if filter_input.value:
                filter_input.value = ""  # Changed → debounce clears the filter
            else:
                self.focus_tree()

    def _kick_filter(self) -> None:
        self._filter_timer = None
        self._filter_files(self.query_one("#tree-filter", Input).value.strip())

    @work(exclusive=True, thread=True, group="tree-filter")
    def _filter_files(self, pattern: str) -> None:
        """Walk the work tree for name matches off the UI thread — a big
        repository must not stall the app between keystrokes."""
        worker = get_current_worker()
        if pattern:
            files, dirs, truncated = match_file_names(
                self.repo_path, pattern, is_cancelled=lambda: worker.is_cancelled
            )
            result: tuple[set[Path], set[Path]] | None = (files, dirs)
        else:
            result, truncated = None, False
        if not worker.is_cancelled:  # superseded by a newer pattern — stay quiet
            self.app.call_from_thread(self._apply_filter, result, truncated)

    def _apply_filter(self, result: tuple[set[Path], set[Path]] | None,
                      truncated: bool) -> None:
        tree = self.query_one(WorkTree)
        tree.set_name_filter(result)
        title = self.query_one("#explorer-title", Static)
        if result is None:
            title.update("Project")
        else:
            count = len(result[0])
            label = f"Project — {count} match" + ("" if count == 1 else "es")
            if truncated:
                label += f" (first {FILTER_LIMIT})"
            title.update(label)
        tree.reload()
        if result is not None:
            tree.expand_matches()

    def find_in_files(self) -> None:
        """Push the project-wide text search; the chosen match opens in an
        editor subtab with the occurrence selected."""

        def on_result(hit: SearchHit | None) -> None:
            if hit is not None:
                self.open_path(hit.path,
                               location=(hit.line, hit.spans[0][0], hit.spans[0][1]))

        self.app.push_screen(FindInFilesModal(self.repo_path), on_result)

    # ---- file management -----------------------------------------------------------

    def new_file(self, at: Path | None) -> None:
        """Prompt for a name and create an empty file near the tree cursor:
        inside a selected directory, beside a selected file."""
        base = at if at is not None else self.repo_path
        if not base.is_dir():
            base = base.parent

        def on_result(name: str | None) -> None:
            if name:
                self.create_file(base, name)

        self.app.push_screen(
            FileNameModal(
                f"New file in {self._display(base)} — subdirectories in the "
                "name are created as needed.",
                title="New file",
            ),
            on_result,
        )

    def create_file(self, base: Path, name: str) -> None:
        path = self._resolve(base, name)
        if path is None:
            return
        if path.exists():
            self.notify(f"{self._display(path)} already exists",
                        severity="warning", title="Explorer")
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self.refresh_tree()
        self.open_path(path)

    def new_folder(self, at: Path | None) -> None:
        """Prompt for a name and create a folder near the tree cursor:
        inside a selected directory, beside a selected file."""
        base = at if at is not None else self.repo_path
        if not base.is_dir():
            base = base.parent

        def on_result(name: str | None) -> None:
            if name:
                self.create_folder(base, name)

        self.app.push_screen(
            FileNameModal(
                f"New folder in {self._display(base)} — nested folders in the "
                "name are created as needed.\n\nNote: git only tracks files, "
                "so an empty folder won't appear in Local Changes until it "
                "has one.",
                title="New folder",
                placeholder="Folder name",
            ),
            on_result,
        )

    def create_folder(self, base: Path, name: str) -> None:
        path = self._resolve(base, name)
        if path is None:
            return
        if path.exists():
            self.notify(f"{self._display(path)} already exists",
                        severity="warning", title="Explorer")
            return
        try:
            path.mkdir(parents=True)
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self.refresh_tree()

    def rename_entry(self, path: Path | None) -> None:
        """Prompt (prefilled) and rename the selected file or directory."""
        if path is None or path == self.repo_path:
            return

        def on_result(name: str | None) -> None:
            if name:
                self.rename_path(path, name)

        self.app.push_screen(
            FileNameModal(
                f"Rename {self._display(path)}.",
                initial=path.name,
                title="Rename",
            ),
            on_result,
        )

    def rename_path(self, path: Path, name: str) -> None:
        target = self._resolve(path.parent, name)
        if target is None or target == path:
            return
        if target.exists():
            self.notify(f"{self._display(target)} already exists",
                        severity="warning", title="Explorer")
            return
        if not self.flush_all():
            return  # don't rename under a buffer that couldn't be saved
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self._retarget_editors(path, target)
        self.refresh_tree()

    def delete_entry(self, path: Path | None) -> None:
        """Confirm, then delete the selected file (or empty directory)."""
        if path is None or path == self.repo_path:
            return
        if path.is_dir() and any(path.iterdir()):
            self.notify(f"{self._display(path)} is not empty — delete its "
                        "contents first", severity="warning", title="Explorer")
            return

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                self.delete_path(path)

        kind = "directory" if path.is_dir() else "file"
        self.app.push_screen(
            ConfirmModal(
                f"Delete {self._display(path)}?\n\nThe {kind} is removed from "
                "disk. A tracked file can be restored with Rollback in Local "
                "Changes; untracked content is lost.",
                title="Delete",
            ),
            on_result,
        )

    def delete_path(self, path: Path) -> None:
        try:
            if path.is_dir():
                path.rmdir()  # empty directories only — checked before the modal
            else:
                path.unlink()
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        editor = self._editor_for(path)
        if editor is not None:
            # the file is gone: a pending autosave would recreate it, so the
            # buffer is discarded and its subtab closed
            editor.discard()
            pane = editor.query_ancestor(TabPane)
            if pane is not None and pane.id:
                self._remove_panes([pane.id])
        self.refresh_tree()

    # ---- helpers ---------------------------------------------------------------------

    def _resolve(self, base: Path, name: str) -> Path | None:
        """Resolve a user-typed name against a directory, refusing anything
        that would escape the repository work tree."""
        path = (base / name).resolve()
        if not self._inside_work_tree(path):
            self.notify(f"{name!r} is not a valid name inside the repository",
                        severity="warning", title="Explorer")
            return None
        return path

    def _inside_work_tree(self, resolved: Path) -> bool:
        """True when an already-resolved path sits inside the work tree and
        not under .git. The .git comparison is casefolded: macOS filesystems
        are case-insensitive but resolve() keeps the literal spelling, so
        '.GIT/hooks' would otherwise slip past and write into the real .git."""
        root = self.repo_path.resolve()
        if not resolved.is_relative_to(root) or resolved == root:
            return False
        return all(part.casefold() != ".git"
                   for part in resolved.relative_to(root).parts)

    def _retarget_editors(self, old: Path, new: Path) -> None:
        """Keep open editors pointing at files that were just renamed,
        directly or via their parent directory."""
        for editor in self.query(EditorPanel):
            path = editor.path
            if path == old:
                editor.retarget(new)
            elif path.is_relative_to(old):
                editor.retarget(new / path.relative_to(old))
            else:
                continue
            self._refresh_tab_label(editor)

    def _display(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.repo_path)) or "the repository root"
        except ValueError:
            return str(path)
