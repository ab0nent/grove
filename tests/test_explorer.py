"""Explorer tab: work tree browsing and file editing, end-to-end."""

from textual.widgets import TabbedContent, TextArea

from grove.app import GroveApp
from grove.views.explorer_view import EditorPanel, ExplorerView, WorkTree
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

        await pilot.press("ctrl+s")
        await pilot.pause(0.1)
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "Xone\nmore\n"


async def test_escape_returns_to_tree_and_keeps_file_open(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("escape")
        assert isinstance(app.focused, WorkTree)
        assert view.editor.path == repo / "a.txt"
        # escape from the tree is the app-level quit (confirmed), not a crash
        await pilot.press("escape")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], ConfirmModal)
        await pilot.press("escape")  # cancel the quit


async def test_dirty_buffer_guards_opening_another_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Z")
        assert view.editor.dirty

        view.open_path(repo / "b.txt")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], ConfirmModal)
        await pilot.press("escape")  # cancel: keep editing a.txt
        await pilot.pause(0.1)
        assert view.editor.path == repo / "a.txt"
        assert view.editor.dirty

        view.open_path(repo / "b.txt")
        await pilot.pause(0.1)
        await pilot.press("enter")  # confirm the discard
        await pilot.pause(0.1)
        assert view.editor.path == repo / "b.txt"
        assert view.editor.query_one("#editor-area", TextArea).text == "two\n"
        assert not view.editor.dirty
        assert (repo / "a.txt").read_text() == "one\nmore\n"  # never written


async def test_reopening_same_dirty_file_needs_no_confirmation(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Z")
        view.open_path(repo / "a.txt")  # reselecting the open file reloads it
        await pilot.pause(0.1)
        assert not isinstance(app.screen_stack[-1], ConfirmModal)
        assert not view.editor.dirty  # buffer reloaded from disk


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


async def test_quit_confirmation_mentions_unsaved_changes(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        await pilot.press("Z")
        await pilot.press("escape")  # back to the tree
        await pilot.press("q")
        await pilot.pause(0.1)
        modal = app.screen_stack[-1]
        assert isinstance(modal, ConfirmModal)
        assert "unsaved changes" in modal.summary
        assert "a.txt" in modal.summary
        await pilot.press("escape")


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


async def test_ctrl_s_footer_key_hidden_without_open_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        editor = view.query_one(EditorPanel)
        assert editor.check_action("save", ()) is None
        view.open_path(repo / "a.txt")
        await pilot.pause(0.1)
        assert editor.check_action("save", ()) is True
