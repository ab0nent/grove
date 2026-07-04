"""Explorer tab: work tree browsing, auto-saving editor, file management."""

from textual.widgets import Input, TabbedContent, TextArea

from grove.app import GroveApp
from grove.views.explorer_view import (
    EditorPanel,
    ExplorerView,
    FileNameModal,
    WorkTree,
)
from grove.widgets.confirm_modal import ConfirmModal


async def open_explorer(app, pilot):
    await pilot.press("6")
    await pilot.pause(0.2)
    assert app.query_one(TabbedContent).active == "tab-explorer"
    return app.query_one(ExplorerView)


async def test_tab_opens_with_tree_focused(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        assert isinstance(app.focused, WorkTree)
        editor = view.editor
        assert editor.path is None
        assert not editor.query_one("#editor-area", TextArea).display


async def test_open_edit_save_roundtrip(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        editor = view.editor
        area = editor.query_one("#editor-area", TextArea)
        assert area.text == "one\nmore\n"
        assert app.focused is area  # opening a file moves focus into the editor
        assert not editor.dirty

        await pilot.press("X")
        assert editor.dirty
        assert "modified" in str(editor.border_subtitle)

        await pilot.press("ctrl+s")  # manual save, ahead of the autosave timer
        await pilot.pause(0.1)
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "Xone\nmore\n"


async def test_click_previews_without_stealing_focus(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        view.select_path(repo / "a.txt", from_click=True)  # what a tree click does
        await pilot.pause(0.1)
        area = view.editor.query_one("#editor-area", TextArea)
        assert area.text == "one\nmore\n"  # loaded on the right...
        assert app.focused is tree        # ...but the tree keeps focus
        view.select_path(repo / "b.txt", from_click=True)  # clicking around previews
        await pilot.pause(0.1)
        assert area.text == "two\n"
        assert app.focused is tree
        # clicking back on the already-open file leaves focus alone too — a
        # click into the editor pane is what moves focus there
        area.focus()
        view.select_path(repo / "b.txt", from_click=True)
        await pilot.pause(0.1)
        assert app.focused is area  # unchanged by the tree click handler


async def test_real_mouse_click_previews_end_to_end(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        for _ in range(50):
            if tree.root.children:
                break
            await pilot.pause(0.05)
        # rows: repo root, a.txt, b.txt (.git filtered out) — offset is
        # widget-relative, so the border shifts every row down by one
        await pilot.click(tree, offset=(8, 2))
        await pilot.pause(0.2)
        assert view.editor.path == repo / "a.txt"  # a real click loads the file...
        assert app.focused is tree                  # ...and the tree keeps focus
        # keyboard enter on the same node steps into the editor
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert app.focused is view.editor.query_one("#editor-area", TextArea)


async def test_keyboard_enter_opens_and_focuses_editor(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.select_path(repo / "a.txt")  # what enter on the tree does
        await pilot.pause(0.1)
        area = view.editor.query_one("#editor-area", TextArea)
        assert area.text == "one\nmore\n"
        assert app.focused is area  # keyboard enter steps straight in


async def test_edits_autosave_after_typing_stops(repo, monkeypatch):
    monkeypatch.setattr(EditorPanel, "AUTOSAVE_DELAY", 0.1)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Y")
        assert view.editor.dirty
        for _ in range(50):
            if not view.editor.dirty:
                break
            await pilot.pause(0.05)
        assert not view.editor.dirty
        assert (repo / "a.txt").read_text() == "Yone\nmore\n"


async def test_escape_flushes_and_returns_to_tree(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Z")
        await pilot.press("escape")  # leaves the editor and saves the pending edit
        assert isinstance(app.focused, WorkTree)
        assert view.editor.path == repo / "a.txt"  # the file stays open
        assert not view.editor.dirty
        assert (repo / "a.txt").read_text() == "Zone\nmore\n"


async def test_switching_files_flushes_the_previous_one(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Q")
        view.open_path(repo / "b.txt")  # no confirmation — the edit is saved, not lost
        await pilot.pause(0.1)
        assert not isinstance(app.screen_stack[-1], ConfirmModal)
        assert view.editor.path == repo / "b.txt"
        assert view.editor.query_one("#editor-area", TextArea).text == "two\n"
        assert (repo / "a.txt").read_text() == "Qone\nmore\n"


async def test_quit_flushes_pending_edit(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("W")
        await pilot.press("escape")  # to the tree
        await pilot.press("q")       # quit is confirmed, and the edit is already safe
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], ConfirmModal)
        assert (repo / "a.txt").read_text() == "Wone\nmore\n"
        await pilot.press("escape")  # stay


async def test_new_file_via_key_and_modal(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        await pilot.press("n")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], FileNameModal)
        app.screen_stack[-1].query_one(Input).value = "notes.md"
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert (repo / "notes.md").exists()
        assert view.editor.path == repo / "notes.md"  # created file opens right away


async def test_new_folder_via_key_and_modal(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        await pilot.press("d")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], FileNameModal)
        app.screen_stack[-1].query_one(Input).value = "assets/img"
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert (repo / "assets" / "img").is_dir()
        assert view.editor.path is None  # a folder opens nothing


async def test_create_folder_refuses_existing_and_escaping(repo):
    (repo / "docs").mkdir()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_folder(repo, "docs")
        view.create_folder(repo, "../outside")
        await pilot.pause(0.1)
        assert (repo / "docs").is_dir()  # untouched
        assert not (repo.parent / "outside").exists()


async def test_create_file_makes_parent_directories(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, "docs/guide/intro.md")
        await pilot.pause(0.2)
        assert (repo / "docs" / "guide" / "intro.md").exists()
        assert view.editor.path == repo / "docs" / "guide" / "intro.md"


async def test_create_refuses_escaping_the_repo(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, "../outside.txt")
        view.create_file(repo, ".git/hook.py")
        await pilot.pause(0.1)
        assert not (repo.parent / "outside.txt").exists()
        assert not (repo / ".git" / "hook.py").exists()


async def test_create_refuses_existing_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, "a.txt")
        await pilot.pause(0.1)
        assert (repo / "a.txt").read_text() == "one\nmore\n"  # untouched
        assert view.editor.path is None  # nothing was opened


async def test_rename_follows_the_open_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("R")  # pending edit must survive the rename
        view.rename_path(repo / "a.txt", "renamed.txt")
        await pilot.pause(0.1)
        assert not (repo / "a.txt").exists()
        assert (repo / "renamed.txt").read_text() == "Rone\nmore\n"
        assert view.editor.path == repo / "renamed.txt"
        assert str(view.editor.border_title) == "renamed.txt"


async def test_rename_directory_retargets_open_file(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "mod.py").write_text("x = 1\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "pkg" / "mod.py")
        await pilot.pause(0.1)
        view.rename_path(repo / "pkg", "core")
        await pilot.pause(0.1)
        assert (repo / "core" / "mod.py").exists()
        assert view.editor.path == repo / "core" / "mod.py"


async def test_rename_refuses_existing_target(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.rename_path(repo / "a.txt", "b.txt")
        await pilot.pause(0.1)
        assert (repo / "a.txt").exists()
        assert (repo / "b.txt").read_text() == "two\n"  # untouched


async def test_delete_file_behind_confirmation(repo):
    (repo / "scratch.txt").write_text("tmp\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "scratch.txt")
        await pilot.pause(0.1)
        view.delete_entry(repo / "scratch.txt")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], ConfirmModal)
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert not (repo / "scratch.txt").exists()
        # the open file is gone, so the editor closes back to the placeholder
        assert view.editor.path is None
        assert not view.editor.query_one("#editor-area", TextArea).display


async def test_delete_refuses_non_empty_directory(repo):
    (repo / "keep").mkdir()
    (repo / "keep" / "file.txt").write_text("x\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.delete_entry(repo / "keep")
        await pilot.pause(0.1)
        assert not isinstance(app.screen_stack[-1], ConfirmModal)  # refused outright
        assert (repo / "keep" / "file.txt").exists()


async def test_delete_empty_directory(repo):
    (repo / "empty").mkdir()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.delete_entry(repo / "empty")
        await pilot.pause(0.1)
        await pilot.press("enter")
        await pilot.pause(0.1)
        assert not (repo / "empty").exists()


async def test_binary_file_is_refused(repo):
    (repo / "blob.bin").write_bytes(b"\x00\xff\x00\xff")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "blob.bin")
        await pilot.pause(0.1)
        assert view.editor.path is None  # nothing opened
        assert not view.editor.query_one("#editor-area", TextArea).display


async def test_python_file_gets_syntax_highlighting(repo):
    (repo / "script.py").write_text("print('hi')\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "script.py")
        await pilot.pause(0.1)
        assert view.editor.query_one("#editor-area", TextArea).language == "python"


async def test_tree_hides_git_directory(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        for _ in range(50):
            if tree.root.children:
                break
            await pilot.pause(0.05)
        labels = [str(child.label) for child in tree.root.children]
        assert "a.txt" in labels
        assert ".git" not in labels


async def test_footer_keys_follow_state(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        editor = view.query_one(EditorPanel)
        assert editor.check_action("save", ()) is None  # no file open yet
        tree = view.query_one(WorkTree)
        # the tree cursor starts on the repo root, which can't be renamed/deleted
        assert tree.check_action("rename_entry", ()) is None
        assert tree.check_action("delete_entry", ()) is None
        assert tree.check_action("new_file", ()) is True
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        assert editor.check_action("save", ()) is True
