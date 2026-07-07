"""The Explorer tab's project tree: the work tree minus ``.git``.

Carries the tree-side keys (file management, filter, find in files) and the
click-chain bookkeeping that distinguishes a single click (cursor only) from
keyboard enter or a double click (open the file). The operations themselves
live on ``ExplorerView``, which owns the modals and the editor fix-ups —
this module only walks up to it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Iterable

from textual import work
from textual.binding import Binding
from textual.widgets import DirectoryTree, Tree

from grove.widgets.changes_list import STATUS_STYLES
from grove.widgets.file_icons import file_icon, folder_icons

if TYPE_CHECKING:
    from grove.views.explorer_view import ExplorerView


def _dir_has_content(path: Path) -> bool:
    """Whether a directory has any entries at all. An unreadable directory
    counts as non-empty (contents unknown), so only a provably empty folder
    ever gets the tree's ``(empty)`` marker."""
    try:
        return next(path.iterdir(), None) is not None
    except OSError:
        return True


class WorkTree(DirectoryTree):
    """The repository work tree, minus the ``.git`` directory itself.

    Carries the file-management keys; the operations themselves live on
    ``ExplorerView``, which owns the modals and the editor fix-ups.
    """

    BINDINGS = [
        Binding("n", "new_file", "New file",
                tooltip="Create a new file in the selected directory "
                "(subdirectories in the name are created as needed)"),
        Binding("d", "new_folder", "New folder",
                tooltip="Create a new folder in the selected directory "
                "(nested folders in the name are created as needed)"),
        Binding("m", "rename_entry", "Rename",
                tooltip="Rename the selected file or directory"),
        Binding("x", "delete_entry", "Delete",
                tooltip="Delete the selected file or empty directory from disk "
                "(asks to confirm)"),
        Binding("slash", "filter_tree", "Filter",
                tooltip="Filter the tree to files whose name contains the "
                "typed text (case-insensitive) — esc in the filter clears it"),
        Binding("f", "find_in_files", "Find in files",
                tooltip="Search for text across the project's files, with "
                "match-case and file-extension filters — the chosen match "
                "opens in the editor at its line"),
    ]

    # the click chain behind the next selection event (0 keyboard, 1 single
    # click, 2+ double click) — Tree's messages don't say, and each click of
    # a double click produces its own FileSelected
    _click_chain = 0

    # what the name filter left visible (files to show, directories leading
    # to them) — None while no filter is active. Built by ExplorerView's
    # filter worker from a walk of the work tree, so filter_paths stays a
    # cheap membership test however often directory loads call it.
    _name_filter: tuple[set[Path], set[Path]] | None = None

    # work-tree path → git status letter, from ExplorerView's status worker;
    # render_label tints file names with the Local Changes legend's colors
    # (JetBrains-style VCS file coloring). Replaced wholesale, never mutated.
    _vcs_statuses: dict[Path, str] = {}

    @property
    def _view(self) -> ExplorerView:
        # imported here, not at module level: the view composes this widget,
        # so the modules would otherwise import each other
        from grove.views.explorer_view import ExplorerView

        return self.query_ancestor(ExplorerView)

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        entries = [path for path in paths if path.name != ".git"]
        if self._name_filter is None:
            return entries
        files, dirs = self._name_filter
        return [path for path in entries
                if (path in dirs if path.is_dir() else path in files)]

    def set_name_filter(self, sets: tuple[set[Path], set[Path]] | None) -> None:
        self._name_filter = sets

    def set_vcs_statuses(self, statuses: dict[Path, str]) -> None:
        self._vcs_statuses = statuses

    @property
    def filter_active(self) -> bool:
        return self._name_filter is not None

    @work(exclusive=True, group="tree-filter-expand")
    async def expand_matches(self) -> None:
        """Expand every directory the name filter left visible — each one
        leads to a match, so the filtered tree shows its results at once.
        Bounded, and bails out if the filter is cleared mid-walk."""
        expanded = 0
        queue = [self.root]
        while queue and expanded < 400 and self._name_filter is not None:
            node = queue.pop(0)
            if node.data is None or not node.allow_expand:
                continue
            try:
                # same guard as reveal: an auto-refresh reload can orphan the
                # load queue mid-walk — bail out rather than hang
                async with asyncio.timeout(2.0):
                    await self._add_to_load_queue(node)
            except TimeoutError:
                return
            node.expand()
            expanded += 1
            queue.extend(node.children)

    def render_label(self, node, base_style, style):
        # per-file-type icons (file_icons.py): emoji by default, Nerd Font
        # glyphs with colors behind the config flag. The base renderer reads
        # the ICON_* class attributes off self, so setting them as instance
        # attributes just before delegating swaps the icon for exactly this
        # node while keeping all of the base label styling.
        entry = node.data
        color: str | None = None
        status: str | None = None
        empty = False
        if entry is not None:
            nerd = self.app.config.nerd_font_icons
            if node.allow_expand:
                empty = not _dir_has_content(entry.path)
                self.ICON_NODE, self.ICON_NODE_EXPANDED = folder_icons(nerd=nerd, empty=empty)
            else:
                self.ICON_FILE, color = file_icon(entry.path.name, nerd=nerd)
                status = self._vcs_statuses.get(entry.path)
        text = super().render_label(node, base_style, style)
        if color is not None and self.is_mounted:  # unmounted: no icon prefix yet
            text.stylize(color, 0, len(self.ICON_FILE.rstrip()))
        if (
            status is not None
            and self.is_mounted
            # the focused cursor row's $primary background would swallow the
            # tint (modified files share that exact color) — the cursor style
            # already marks the name there
            and not (self.has_focus and node is self.cursor_node)
        ):
            # the name carries its VCS status color, exactly the Local Changes
            # legend (modified blue, added green, untracked yellow, …)
            from grove.ui import theme

            text.stylize(
                theme.status_style(
                    self.app.current_theme,
                    status,
                    STATUS_STYLES.get(status, ""),
                ),
                len(self.ICON_FILE),
                len(text),
            )
        if empty:
            # a collapsed folder gives no other clue whether expanding it
            # would show anything (Nerd Font mode also outlines the icon)
            text.append(" (empty)", "dim")
        return text

    def _on_click(self, event) -> None:
        # runs alongside Tree's own _on_click (every MRO handler is
        # dispatched), which does the actual selecting — this only remembers
        # how the coming FileSelected was produced
        self._click_chain = event.chain

    def consume_click(self) -> int:
        """The click chain behind the next selection event: 0 for keyboard,
        1 for a single click, 2+ for a double click."""
        chain, self._click_chain = self._click_chain, 0
        return chain

    @property
    def cursor_path(self) -> Path | None:
        node = self.cursor_node
        return None if node is None or node.data is None else node.data.path

    def action_new_file(self) -> None:
        self._view.new_file(self.cursor_path)

    def action_new_folder(self) -> None:
        self._view.new_folder(self.cursor_path)

    def action_rename_entry(self) -> None:
        self._view.rename_entry(self.cursor_path)

    def action_delete_entry(self) -> None:
        self._view.delete_entry(self.cursor_path)

    def action_filter_tree(self) -> None:
        self._view.focus_filter()

    def action_find_in_files(self) -> None:
        self._view.find_in_files()

    @work
    async def reveal(self, path: Path) -> None:
        """Expand the tree down to *path*, move the cursor onto it, and focus
        the tree — the locate control. Directory contents load lazily on a
        queue, so each level is awaited before its child can be looked up."""
        try:
            parts = path.resolve().relative_to(Path(self.path).resolve()).parts
        except ValueError:
            return  # not under the work tree
        node = self.root
        for part in parts:
            if node.data is None or not node.allow_expand:
                return
            try:
                # the timeout covers an auto-refresh reload orphaning the
                # load queue mid-reveal — bail out rather than hang
                async with asyncio.timeout(2.0):
                    await self._add_to_load_queue(node)
            except TimeoutError:
                return
            node.expand()
            child = next(
                (c for c in node.children
                 if c.data is not None and c.data.path.name == part),
                None,
            )
            if child is None:
                return  # gone from disk (deleted or renamed outside)
            node = child
        self.move_cursor(node)
        self.focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("rename_entry", "delete_entry"):
            path = self.cursor_path
            # the repo root itself can't be renamed or deleted
            if path is None or path == Path(self.path):
                return None
        return True

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        # the m/x gate above follows the cursor, but check_action results are
        # only re-evaluated on an explicit refresh — without this the footer
        # keeps the key set computed at focus time (e.g. rename/delete stay
        # hidden after moving off the root, or visible after moving onto it)
        self.screen.refresh_bindings()
