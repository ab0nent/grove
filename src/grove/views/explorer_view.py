"""Explorer tab: the project work tree | an editor for the selected file.

This is Grove's one general write surface outside the sanctioned git
mutations, and it sits outside the read-only story the same way the
Terminal tab does: what happens here is the user's own edit. Grove never
generates or alters file content itself — a save writes back exactly the
bytes the user typed, and none of it goes through ``GitService``. The
result is an ordinary working-tree change that shows up in Local Changes
through the auto-refresh poll, where it can be reviewed, committed, or
rolled back like any other local change.

Key model: selecting a file in the tree opens it in the editor and moves
focus there; while editing, printable keys type into the file (so the app
tab/quit keys are simply characters), ``ctrl+s`` saves, and ``escape``
returns to the tree. Opening another file while the editor holds unsaved
changes asks to confirm the discard first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import DirectoryTree, Static, TextArea
from textual.widgets.text_area import LanguageDoesNotExist

from grove.widgets.confirm_modal import ConfirmModal

# TextArea language per file suffix — only ever applied when the language is
# actually available (the textual[syntax] extra), so a lean install just
# degrades to plain text
_LANGUAGES = {
    ".py": "python",
    ".pyi": "python",
    ".md": "markdown",
    ".markdown": "markdown",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".sql": "sql",
    ".java": "java",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".xml": "xml",
    ".svg": "xml",
}

# refuse to open files past this size — a TUI editor is for source files,
# and a runaway buffer would freeze the whole app
_MAX_FILE_BYTES = 1_000_000


class WorkTree(DirectoryTree):
    """The repository work tree, minus the ``.git`` directory itself."""

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        return [path for path in paths if path.name != ".git"]


class EditorPanel(Vertical):
    """The editor side: a code ``TextArea`` for the open file, or a placeholder.

    Owns the open path and the dirty flag; the view coordinates which file
    gets opened (including the unsaved-changes confirmation).
    """

    BINDINGS = [
        # priority: a focused TextArea would otherwise swallow the keys
        Binding("ctrl+s", "save", "Save", priority=True,
                tooltip="Write the editor's contents back to the file on disk"),
        Binding("escape", "leave", "To tree", priority=True,
                tooltip="Return focus to the file tree (the file stays open)"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.path: Path | None = None
        self.dirty = False

    def compose(self) -> ComposeResult:
        placeholder = Static(
            "No file open — select one in the tree.", id="editor-placeholder"
        )
        placeholder.tooltip = (
            "The editor is empty — pick a file in the work tree on the left to open it"
        )
        yield placeholder
        # no tooltip on the TextArea, same as the commit-message editors: a
        # tooltip popping over a large editing surface is intrusive
        yield TextArea(id="editor-area", show_line_numbers=True, soft_wrap=False,
                       tab_behavior="indent")

    def on_mount(self) -> None:
        self.border_title = "Editor"
        self._show_editor(False)

    def _show_editor(self, open_: bool) -> None:
        self.query_one("#editor-area", TextArea).display = open_
        self.query_one("#editor-placeholder", Static).display = not open_

    # ---- open / save -------------------------------------------------------------

    def open_file(self, path: Path) -> bool:
        """Load a file into the editor; returns False (with a notification)
        for binary, non-UTF-8, oversized, or unreadable files."""
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                self.notify(f"{path.name} is too large to edit here (over 1 MB)",
                            severity="warning", title="Explorer")
                return False
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            self.notify(f"{path.name} is not a UTF-8 text file",
                        severity="warning", title="Explorer")
            return False
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return False
        editor = self.query_one("#editor-area", TextArea)
        with self.prevent(TextArea.Changed):  # loading is not an edit
            editor.load_text(text)
        language = _LANGUAGES.get(path.suffix.lower())
        try:
            editor.language = language if language in editor.available_languages else None
        except LanguageDoesNotExist:
            # tree-sitter is importable but this language's package isn't
            # (a partial syntax install) — degrade to plain text, don't crash
            editor.language = None
        self.path = path
        self.dirty = False
        self._show_editor(True)
        self._update_title()
        self.refresh_bindings()  # the ctrl+s footer key appears with a file open
        editor.focus()
        return True

    def action_save(self) -> None:
        if self.path is None:
            return
        # the document reassembles with its detected newline style, so a CRLF
        # file round-trips unchanged; write bytes to skip any re-translation
        text = self.query_one("#editor-area", TextArea).text
        try:
            self.path.write_bytes(text.encode("utf-8"))
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self.dirty = False
        self._update_title()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        event.stop()
        if self.path is not None and not self.dirty:
            self.dirty = True
            self._update_title()

    def _update_title(self) -> None:
        if self.path is None:
            self.border_title = "Editor"
            self.border_subtitle = ""
            return
        try:
            name = self.path.relative_to(self.app.repo_path)
        except ValueError:
            name = self.path
        self.border_title = str(name)
        self.border_subtitle = "● modified" if self.dirty else ""

    # ---- focus -------------------------------------------------------------------

    def action_leave(self) -> None:
        # the sibling tree inside the same ExplorerView, like CommitPanel's leave
        self.query_ancestor(ExplorerView).focus_tree()

    def focus_editor(self) -> bool:
        """Focus the editor if a file is open; returns whether it did."""
        if self.path is None:
            return False
        self.query_one("#editor-area", TextArea).focus()
        return True

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "save" and self.path is None:
            return None  # nothing to save yet — hide the footer key too
        return True


class ExplorerView(Horizontal):
    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        self.repo_path = repo_path

    def compose(self) -> ComposeResult:
        tree = WorkTree(self.repo_path, id="explorer-tree")
        tree.border_title = "Work Tree"
        tree.tooltip = (
            "The repository's work tree — select a file to open it in the editor"
        )
        yield tree
        yield EditorPanel()

    @property
    def editor(self) -> EditorPanel:
        return self.query_one(EditorPanel)

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        self.open_path(event.path)

    def open_path(self, path: Path) -> None:
        """Open a file in the editor, confirming first when it would discard
        unsaved changes to another file."""
        editor = self.editor
        if editor.dirty and editor.path is not None and editor.path != path:
            current = editor.border_title

            def on_result(confirmed: bool | None) -> None:
                if confirmed:
                    editor.open_file(path)

            self.app.push_screen(
                ConfirmModal(
                    f"Open {path.name}?\n\nUnsaved changes to {current} "
                    "will be discarded.",
                    title="Discard changes",
                ),
                on_result,
            )
            return
        editor.open_file(path)

    def refresh_tree(self) -> None:
        """Reload the work tree (expansion is preserved); the open editor
        buffer is deliberately left alone."""
        self.query_one(WorkTree).reload()

    def focus_tree(self) -> None:
        self.query_one(WorkTree).focus()

    def focus_pane(self) -> None:
        """Focus the editor when a file is open, else the tree — mirrors how
        the Terminal tab drops straight back into the active shell."""
        if not self.editor.focus_editor():
            self.focus_tree()
