"""Explorer tab: the project work tree | an editor for the selected file.

This is Grove's one general write surface outside the sanctioned git
mutations, and it sits outside the read-only story the same way the
Terminal tab does: what happens here is the user's own edit. Grove never
generates or alters file content itself — a save writes back exactly the
bytes the user typed, file operations (new / rename / delete) run on the
user's explicit prompt or confirmation, and none of it goes through
``GitService``. The results are ordinary working-tree changes that show up
in Local Changes through the auto-refresh poll, where they can be
reviewed, committed, or rolled back like any other local change.

Key model: clicking a file in the tree loads it into the editor while
focus stays on the tree, so clicking around previews files; ``enter`` on
a file (or a click into the editor pane) steps into the editor to edit.
While editing, printable keys type into the file (so the app tab/quit
keys are simply characters). Edits save themselves a moment
after typing stops, and any pending save is flushed when leaving the
editor (``escape``), opening another file, or quitting — ``ctrl+s`` still
saves immediately. On the tree, ``n`` creates a file and ``d`` a folder
(the name prompt is the confirmation), ``m`` renames the selected file or
directory (prefilled prompt), and ``x`` deletes the selected file — or
empty directory — behind a ``ConfirmModal``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import DirectoryTree, Input, Static, TextArea
from textual.widgets.text_area import LanguageDoesNotExist

from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.footer import GroveFooter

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


class FileNameModal(ModalScreen[str | None]):
    """Prompt for a file name — dismisses with it, or None on cancel.

    The name is required: confirming with an empty input does nothing.
    Like the branch and session name modals, the prompt itself is the
    confirmation for the operation it drives.
    """

    BINDINGS = [
        # priority: the focused Input has its own hidden enter binding, which
        # would otherwise win the key and keep "enter" out of the footer
        Binding("enter", "confirm", "OK", priority=True,
                tooltip="Confirm the file name"),
        Binding("escape", "cancel", "Cancel",
                tooltip="Close without touching any file"),
    ]

    DEFAULT_CSS = """
    FileNameModal {
        align: center middle;
        background: $background 60%;
    }
    #file-name-modal {
        width: 60;
        height: auto;
        border: round $primary;
        border-title-color: $text;
        padding: 1 2;
        background: $surface;
    }
    #file-name-modal Input {
        margin-top: 1;
        background: $boost;
    }
    """

    def __init__(self, summary: str, *, initial: str = "", title: str = "File name",
                 placeholder: str = "File name") -> None:
        super().__init__()
        self.summary = summary
        self.initial = initial
        self.title_text = title
        self.placeholder = placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="file-name-modal"):
            yield Static(self.summary)
            yield Input(
                value=self.initial, placeholder=self.placeholder,
                tooltip="The name, optionally with subdirectories — "
                "enter confirms, esc cancels",
            )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#file-name-modal", Vertical).border_title = self.title_text
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_confirm()

    def action_confirm(self) -> None:
        name = self.query_one(Input).value.strip()
        if name:
            self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)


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
    ]

    # whether the next selection event came from a mouse click (preview) as
    # opposed to keyboard enter (open and edit) — Tree's messages don't say
    _clicked = False

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        return [path for path in paths if path.name != ".git"]

    def _on_click(self, event) -> None:
        # runs alongside Tree's own _on_click (every MRO handler is
        # dispatched), which does the actual selecting — this only remembers
        # that a click, not a key, produced the coming FileSelected
        self._clicked = True

    def consume_click(self) -> bool:
        clicked, self._clicked = self._clicked, False
        return clicked

    @property
    def cursor_path(self) -> Path | None:
        node = self.cursor_node
        return None if node is None or node.data is None else node.data.path

    def action_new_file(self) -> None:
        self.query_ancestor(ExplorerView).new_file(self.cursor_path)

    def action_new_folder(self) -> None:
        self.query_ancestor(ExplorerView).new_folder(self.cursor_path)

    def action_rename_entry(self) -> None:
        self.query_ancestor(ExplorerView).rename_entry(self.cursor_path)

    def action_delete_entry(self) -> None:
        self.query_ancestor(ExplorerView).delete_entry(self.cursor_path)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("rename_entry", "delete_entry"):
            path = self.cursor_path
            # the repo root itself can't be renamed or deleted
            if path is None or path == Path(self.path):
                return None
        return True


class EditorPanel(Vertical):
    """The editor side: a code ``TextArea`` for the open file, or a placeholder.

    Owns the open path, the dirty flag, and the auto-save: an edit schedules
    a save shortly after typing stops, and ``flush`` saves immediately at
    the leave/open/quit boundaries so a buffer is never silently dropped.
    """

    AUTOSAVE_DELAY = 1.0  # seconds after the last keystroke

    BINDINGS = [
        # priority: a focused TextArea would otherwise swallow the keys
        Binding("ctrl+s", "save", "Save", priority=True,
                tooltip="Save the file now (edits also save themselves a moment "
                "after you stop typing)"),
        Binding("escape", "leave", "To tree", priority=True,
                tooltip="Save any pending edit and return focus to the file tree "
                "(the file stays open)"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.path: Path | None = None
        self.dirty = False
        self._save_timer: Timer | None = None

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

    def open_file(self, path: Path, *, focus: bool = True) -> bool:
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
        self._cancel_autosave()  # a stale timer must not save into the new file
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
        if focus:
            editor.focus()
        return True

    def close_file(self) -> None:
        """Back to the placeholder — used when the open file is deleted."""
        self._cancel_autosave()
        self.path = None
        self.dirty = False
        self._show_editor(False)
        self._update_title()
        self.refresh_bindings()

    def retarget(self, path: Path) -> None:
        """Follow the open file to its new path after a rename."""
        self.path = path
        self._update_title()

    def flush(self) -> bool:
        """Save any pending edit right now; True when the buffer is clean."""
        self._cancel_autosave()
        if self.path is None or not self.dirty:
            return True
        # the document reassembles with its detected newline style, so a CRLF
        # file round-trips unchanged; write bytes to skip any re-translation
        text = self.query_one("#editor-area", TextArea).text
        try:
            self.path.write_bytes(text.encode("utf-8"))
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return False
        self.dirty = False
        self._update_title()
        return True

    def action_save(self) -> None:
        self.flush()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        event.stop()
        if self.path is None:
            return
        if not self.dirty:
            self.dirty = True
            self._update_title()
        # save AUTOSAVE_DELAY after the *last* keystroke, not the first
        self._cancel_autosave()
        self._save_timer = self.set_timer(self.AUTOSAVE_DELAY, self.flush)

    def _cancel_autosave(self) -> None:
        if self._save_timer is not None:
            self._save_timer.stop()
            self._save_timer = None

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
        self.flush()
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
        tree.border_title = "Project"
        tree.tooltip = (
            "The repository's work tree — select a file to open it in the editor; "
            "n creates a file, d a folder, m renames, x deletes"
        )
        yield tree
        yield EditorPanel()

    @property
    def editor(self) -> EditorPanel:
        return self.query_one(EditorPanel)

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        self.select_path(event.path, from_click=self.query_one(WorkTree).consume_click())

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        # a directory click must not leak its flag into the next keyboard enter
        self.query_one(WorkTree).consume_click()

    def select_path(self, path: Path, *, from_click: bool = False) -> None:
        """Tree selection. A click previews: the file loads but focus stays
        where the click put it (the tree). Keyboard enter opens and steps
        into the editor."""
        if from_click:
            if self.editor.path != path:
                self.open_path(path, focus=False)
            return
        if self.editor.path == path:
            self.editor.focus_editor()
        else:
            self.open_path(path)

    def open_path(self, path: Path, *, focus: bool = True) -> None:
        """Open a file in the editor, saving any pending edit to the previous
        one first — auto-save means switching files never loses anything."""
        if not self.editor.flush():
            return  # the pending save failed; don't drop the buffer on the floor
        self.editor.open_file(path, focus=focus)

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
        if not self.editor.flush():
            return  # don't rename under a buffer that couldn't be saved
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)
        except OSError as error:
            self.notify(str(error), severity="error", title="Explorer")
            return
        self._retarget_editor(path, target)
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
        if self.editor.path == path:
            self.editor.close_file()
        self.refresh_tree()

    # ---- helpers ---------------------------------------------------------------------

    def _resolve(self, base: Path, name: str) -> Path | None:
        """Resolve a user-typed name against a directory, refusing anything
        that would escape the repository work tree."""
        root = self.repo_path.resolve()
        path = (base / name).resolve()
        inside = path.is_relative_to(root) and path != root
        if not inside or ".git" in path.relative_to(root).parts:
            self.notify(f"{name!r} is not a valid name inside the repository",
                        severity="warning", title="Explorer")
            return None
        return path

    def _retarget_editor(self, old: Path, new: Path) -> None:
        """Keep the open editor pointing at a file that was just renamed,
        directly or via its parent directory."""
        open_path = self.editor.path
        if open_path is None:
            return
        if open_path == old:
            self.editor.retarget(new)
        elif open_path.is_relative_to(old):
            self.editor.retarget(new / open_path.relative_to(old))

    def _display(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.repo_path)) or "the repository root"
        except ValueError:
            return str(path)
