"""Explorer tab: work tree browsing, editor subtabs, auto-save, file management."""

from textual.widgets import DataTable, Input, Markdown, TabbedContent, TextArea, Tree

from grove.app import GroveApp
from grove.views.explorer_view import ExplorerView, _TabControls
from grove.widgets.editor_panel import BlameGutter, EditorPanel
from grove.widgets.file_name_modal import FileNameModal
from grove.widgets.work_tree import WorkTree
from grove.widgets.confirm_modal import ConfirmModal


async def open_explorer(app, pilot):
    await pilot.press("3")
    await pilot.pause(0.2)
    assert app.query_one(TabbedContent).active == "tab-explorer"
    return app.query_one(ExplorerView)


async def wait_for_editor(view, pilot, path):
    for _ in range(50):
        editor = view._editor_for(path)
        if editor is not None:
            await pilot.pause(0.05)
            return editor
        await pilot.pause(0.05)
    raise AssertionError(f"no subtab opened for {path}")


def subtab_count(view):
    return len(view.query("#editor-tabs TabPane"))


def area_of(editor):
    return editor.query_one(TextArea)


async def test_tab_opens_with_tree_focused_and_placeholder(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        assert isinstance(app.focused, WorkTree)
        assert view.active_editor is None
        assert subtab_count(view) == 0
        assert view.query_one("#editor-placeholder").display
        assert not view.query_one(_TabControls).display


async def test_open_edit_save_roundtrip(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        assert area_of(editor).text == "one\nmore\n"
        assert app.focused is area_of(editor)  # programmatic open steps in
        assert not editor.dirty

        await pilot.press("X")
        assert editor.dirty
        assert "modified" in str(editor.border_subtitle)

        await pilot.press("ctrl+s")  # manual save, ahead of the autosave timer
        await pilot.pause(0.1)
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "Xone\nmore\n"


async def test_each_file_gets_its_own_subtab(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.select_path(repo / "a.txt", click_chain=2)
        editor_a = await wait_for_editor(view, pilot, repo / "a.txt")
        view.select_path(repo / "b.txt", click_chain=2)
        editor_b = await wait_for_editor(view, pilot, repo / "b.txt")
        assert subtab_count(view) == 2
        assert view.active_editor is editor_b  # the new subtab activates

        # re-opening an open file activates its subtab, never a duplicate
        view.select_path(repo / "a.txt", click_chain=2)
        await pilot.pause(0.2)
        assert subtab_count(view) == 2
        assert view.active_editor is editor_a


async def test_single_click_selects_without_opening(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        view.select_path(repo / "a.txt", click_chain=1)  # what a tree click does
        await pilot.pause(0.3)
        assert subtab_count(view) == 0  # no preview — a single click opens nothing
        assert app.focused is tree


def node_offset(tree, node):
    """Widget-relative (x, y) of *node*'s row, however the tree is styled —
    hard-coded row math breaks whenever a border or title row moves."""
    shift = tree.content_region.offset - tree.region.offset
    return (8 + shift.x, node.line - tree.scroll_offset.y + shift.y)


async def test_real_mouse_clicks_end_to_end(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        for _ in range(50):
            if tree.root.children:
                break
            await pilot.pause(0.05)
        target = tree.root.children[0]  # a.txt (b.txt after it, .git filtered out)
        assert target.data.path.name == "a.txt"
        await pilot.click(tree, offset=node_offset(tree, target))  # single: cursor only
        await pilot.pause(0.3)
        assert subtab_count(view) == 0
        assert app.focused is tree
        assert tree.cursor_node is target
        await pilot.double_click(tree, offset=node_offset(tree, target))  # double opens
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.pause(0.1)
        assert app.focused is area_of(editor)


async def test_keyboard_enter_opens_and_focuses_editor(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.select_path(repo / "a.txt")  # what enter on the tree does
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        assert app.focused is area_of(editor)


async def test_close_active_subtab(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        view.open_path(repo / "b.txt")
        editor_b = await wait_for_editor(view, pilot, repo / "b.txt")
        await pilot.press("W")  # pending edit in b.txt must be saved by the close
        view.close_active()
        await pilot.pause(0.2)
        assert subtab_count(view) == 1
        assert view._editor_for(repo / "b.txt") is None
        assert (repo / "b.txt").read_text() == "Wtwo\n"  # flushed, not lost
        # the surviving subtab is active and, since focus was inside the
        # removed one, focus lands in its editor
        assert view.active_editor is view._editor_for(repo / "a.txt")
        assert editor_b.path == repo / "b.txt"  # the detached panel is inert


async def test_ctrl_w_closes_from_inside_the_editor(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("ctrl+w")
        await pilot.pause(0.2)
        assert subtab_count(view) == 0
        assert isinstance(app.focused, WorkTree)  # nothing left — back to the tree
        assert view.query_one("#editor-placeholder").display


async def test_close_all_subtabs(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("A")  # a pending edit in a background subtab
        view.open_path(repo / "b.txt")
        await wait_for_editor(view, pilot, repo / "b.txt")
        view.close_all()
        await pilot.pause(0.2)
        assert subtab_count(view) == 0
        assert (repo / "a.txt").read_text() == "Aone\nmore\n"  # flushed on close
        assert view.query_one("#editor-placeholder").display


async def test_per_tab_close_control_via_real_click(repo):
    """Each subtab label carries its own ✕. Clicking the ✕ of a background
    subtab closes exactly that subtab without activating it (see _EditorTab),
    so the subtab the user was on stays active."""
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        view.open_path(repo / "b.txt")
        editor_b = await wait_for_editor(view, pilot, repo / "b.txt")
        tabs = view.query_one("#editor-tabs", TabbedContent)
        pane_b = tabs.active
        pane_a = next(p.id for p in view.query("#editor-tabs TabPane")
                      if p.id != pane_b)
        # the ✕ is the last cell of "a.txt ✕" — plus 1 for the tab's padding
        await pilot.click(tabs.get_tab(pane_a), offset=(len("a.txt ") + 1, 0))
        await pilot.pause(0.3)
        assert subtab_count(view) == 1
        assert view._editor_for(repo / "a.txt") is None
        assert view.active_editor is editor_b  # still on the tab the user was on


async def test_close_editor_tab_action_saves_pending_edit(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("A")  # pending edit must be saved by the ✕ close
        tabs = view.query_one("#editor-tabs", TabbedContent)
        app.action_close_editor_tab(tabs.active)
        await pilot.pause(0.2)
        assert subtab_count(view) == 0
        assert (repo / "a.txt").read_text() == "Aone\nmore\n"  # flushed, not lost
        app.action_close_editor_tab("edit-999")  # unknown pane id is a no-op
        await pilot.pause(0.1)


async def test_dirty_marker_appears_in_subtab_label(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        tabs = view.query_one("#editor-tabs", TabbedContent)
        pane_id = tabs.active
        assert str(tabs.get_tab(pane_id).label) == "a.txt ✕"
        await pilot.press("X")
        await pilot.pause(0.1)
        assert str(tabs.get_tab(pane_id).label) == "a.txt ● ✕"
        editor.flush()
        await pilot.pause(0.1)
        assert str(tabs.get_tab(pane_id).label) == "a.txt ✕"


async def test_edits_autosave_after_typing_stops(repo, monkeypatch):
    monkeypatch.setattr(EditorPanel, "AUTOSAVE_DELAY", 0.1)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("Y")
        # with the shortened delay the save can land before we get to look at
        # the dirty flag — poll straight for the autosaved result
        for _ in range(50):
            if not editor.dirty and (repo / "a.txt").read_text() == "Yone\nmore\n":
                break
            await pilot.pause(0.05)
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "Yone\nmore\n"


async def test_escape_flushes_and_returns_to_tree(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("Z")
        await pilot.press("escape")  # leaves the editor and saves the pending edit
        assert isinstance(app.focused, WorkTree)
        assert subtab_count(view) == 1  # the subtab stays open
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "Zone\nmore\n"


async def test_quit_flushes_pending_edits(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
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
        # the created file opens in its own focused subtab right away
        editor = await wait_for_editor(view, pilot, repo / "notes.md")
        assert app.focused is area_of(editor)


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
        assert subtab_count(view) == 0  # a folder opens nothing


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
        assert await wait_for_editor(view, pilot, repo / "docs" / "guide" / "intro.md")


async def test_create_refuses_escaping_the_repo(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, "../outside.txt")
        view.create_file(repo, ".git/hook.py")
        await pilot.pause(0.1)
        assert not (repo.parent / "outside.txt").exists()
        assert not (repo / ".git" / "hook.py").exists()


async def test_create_refuses_git_case_insensitively(repo):
    # macOS filesystems are case-insensitive: '.GIT/…' reaches the real .git
    # unless the guard compares casefolded (it must also refuse a literal
    # '.GIT' directory on a case-sensitive filesystem)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, ".GIT/hooks/pre-commit")
        view.create_file(repo, ".Git/config-extra")
        await pilot.pause(0.1)
        assert not (repo / ".git" / "hooks" / "pre-commit").exists()
        assert not (repo / ".GIT" / "hooks" / "pre-commit").exists()
        assert not (repo / ".git" / "config-extra").exists()
        assert not (repo / ".Git" / "config-extra").exists()


async def test_open_path_refuses_files_under_git(repo):
    # a markdown link (or any other route into open_path) must not open a
    # file under .git in an editor, whose auto-save would write it back
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / ".git" / "config")
        await pilot.pause(0.2)
        assert subtab_count(view) == 0


async def test_open_path_refuses_symlink_out_of_the_repo(repo):
    outside = repo.parent / "outside-secret.txt"
    outside.write_text("secret\n")
    (repo / "link.txt").symlink_to(outside)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "link.txt")
        await pilot.pause(0.2)
        assert subtab_count(view) == 0  # saving would write outside the repo


async def test_create_refuses_existing_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.create_file(repo, "a.txt")
        await pilot.pause(0.2)
        assert (repo / "a.txt").read_text() == "one\nmore\n"  # untouched
        assert subtab_count(view) == 0  # nothing was opened


async def test_rename_follows_the_open_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("R")  # pending edit must survive the rename
        view.rename_path(repo / "a.txt", "renamed.txt")
        await pilot.pause(0.1)
        assert not (repo / "a.txt").exists()
        assert (repo / "renamed.txt").read_text() == "Rone\nmore\n"
        assert editor.path == repo / "renamed.txt"
        assert str(editor.border_title) == "renamed.txt"
        tabs = view.query_one("#editor-tabs", TabbedContent)
        assert str(tabs.get_tab(tabs.active).label) == "renamed.txt ✕"


async def test_rename_directory_retargets_open_file(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "mod.py").write_text("x = 1\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "pkg" / "mod.py")
        editor = await wait_for_editor(view, pilot, repo / "pkg" / "mod.py")
        view.rename_path(repo / "pkg", "core")
        await pilot.pause(0.1)
        assert (repo / "core" / "mod.py").exists()
        assert editor.path == repo / "core" / "mod.py"


async def test_rename_refuses_existing_target(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.rename_path(repo / "a.txt", "b.txt")
        await pilot.pause(0.1)
        assert (repo / "a.txt").exists()
        assert (repo / "b.txt").read_text() == "two\n"  # untouched


async def test_delete_open_file_closes_its_subtab(repo):
    (repo / "scratch.txt").write_text("tmp\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "scratch.txt")
        await wait_for_editor(view, pilot, repo / "scratch.txt")
        await pilot.press("E")  # pending edit — the delete must not resurrect it
        view.delete_entry(repo / "scratch.txt")
        await pilot.pause(0.1)
        assert isinstance(app.screen_stack[-1], ConfirmModal)
        await pilot.press("enter")
        await pilot.pause(1.2)  # outlive the autosave delay
        assert not (repo / "scratch.txt").exists()  # not recreated by autosave
        assert subtab_count(view) == 0
        assert view.query_one("#editor-placeholder").display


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
        await pilot.pause(0.3)
        assert subtab_count(view) == 0  # no subtab was opened


async def test_python_file_gets_syntax_highlighting(repo):
    (repo / "script.py").write_text("print('hi')\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "script.py")
        editor = await wait_for_editor(view, pilot, repo / "script.py")
        assert area_of(editor).language == "python"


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


async def test_subtab_keys_only_active_on_the_strip(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        # the tree cursor starts on the repo root, which can't be renamed/deleted
        assert tree.check_action("rename_entry", ()) is None
        assert tree.check_action("delete_entry", ()) is None
        assert tree.check_action("new_file", ()) is True
        # with the tree focused, the subtab keys are hidden (x means delete here)
        assert view.check_action("close_tab", ()) is None
        assert view.check_action("close_all_tabs", ()) is None
        view.open_path(repo / "a.txt")
        await wait_for_editor(view, pilot, repo / "a.txt")
        view.query_one("#editor-tabs Tabs").focus()
        await pilot.pause(0.1)
        assert view.check_action("close_tab", ()) is True
        assert view.check_action("close_all_tabs", ()) is True
        await pilot.press("enter")  # from the strip into the editor
        await pilot.pause(0.1)
        assert app.focused is area_of(view.active_editor)


async def test_tree_icons_follow_file_type_and_config_flag(repo):
    from rich.style import Style

    (repo / "script.py").write_text("pass\n")
    (repo / "pkg").mkdir()
    (repo / "pkg" / "mod.py").write_text("pass\n")
    (repo / "hollow").mkdir()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        for _ in range(50):
            if tree.root.children:
                break
            await pilot.pause(0.05)

        def node_for(name):
            return next(n for n in tree.root.children if n.data.path.name == name)

        # default: per-type emoji, no color styling of the icon
        assert tree.render_label(node_for("script.py"), Style(), Style()).plain.startswith("🐍")
        assert tree.render_label(node_for("a.txt"), Style(), Style()).plain.startswith("📄")
        assert tree.render_label(node_for("pkg"), Style(), Style()).plain.startswith("📁")

        # a provably empty folder is marked; folders with content are not
        assert tree.render_label(node_for("hollow"), Style(), Style()).plain.endswith("(empty)")
        assert not tree.render_label(node_for("pkg"), Style(), Style()).plain.endswith("(empty)")

        # the config flag switches to Nerd Font glyphs with per-type colors
        app.config.nerd_font_icons = True
        label = tree.render_label(node_for("script.py"), Style(), Style())
        assert label.plain.startswith("\ue73c")
        assert any("#ffbc03" in str(span.style) for span in label.spans)
        assert tree.render_label(node_for("pkg"), Style(), Style()).plain.startswith("\uf07b")
        # ...where an empty folder also gets the outline glyph
        label = tree.render_label(node_for("hollow"), Style(), Style())
        assert label.plain.startswith("\uf114")
        assert label.plain.endswith("(empty)")


async def test_footer_rename_delete_follow_the_tree_cursor(repo):
    from textual.widgets._footer import FooterKey

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await open_explorer(app, pilot)

        def footer_actions():
            return {key.action for key in app.query(FooterKey)}

        # the cursor starts on the repo root, which can't be renamed/deleted
        assert "rename_entry" not in footer_actions()
        assert "delete_entry" not in footer_actions()

        await pilot.press("down")  # onto the first real entry
        await pilot.pause(0.1)
        assert "rename_entry" in footer_actions()
        assert "delete_entry" in footer_actions()

        await pilot.press("up")  # back to the root — the keys hide again
        await pilot.pause(0.1)
        assert "rename_entry" not in footer_actions()
        assert "delete_entry" not in footer_actions()


async def test_double_click_opens_and_steps_into_editor(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)

        # double click on an unopened file: opens the subtab and takes focus
        view.select_path(repo / "a.txt", click_chain=2)
        editor_a = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.pause(0.1)
        assert app.focused is area_of(editor_a)

        # ...and on an already-open file: activates its subtab and refocuses
        view.select_path(repo / "b.txt", click_chain=2)
        editor_b = await wait_for_editor(view, pilot, repo / "b.txt")
        await pilot.pause(0.1)
        assert view.active_editor is editor_b
        view.focus_tree()
        view.select_path(repo / "a.txt", click_chain=2)
        await pilot.pause(0.1)
        assert subtab_count(view) == 2
        assert view.active_editor is editor_a
        assert app.focused is area_of(editor_a)


async def test_locate_selects_active_file_in_tree(repo):
    deep = repo / "sub" / "inner" / "deep.txt"
    deep.parent.mkdir(parents=True)
    deep.write_text("x\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        view.open_path(deep)
        await wait_for_editor(view, pilot, deep)

        async def cursor_lands():
            for _ in range(50):
                if tree.cursor_path == deep:
                    return True
                await pilot.pause(0.05)
            return False

        # l on the subtab strip: expands sub/inner, selects, focuses the tree
        view.query_one("#editor-tabs Tabs").focus()
        await pilot.pause(0.1)
        await pilot.press("l")
        assert await cursor_lands()
        assert app.focused is tree

        # the ⌖ locate mouse control does the same (a real click, so the
        # @click action must resolve on the controls widget itself)
        await pilot.press("up")  # move the cursor off the file first
        assert tree.cursor_path != deep
        await pilot.click("#editor-tab-controls", offset=(1, 0))
        assert await cursor_lands()


async def test_annotate_shows_blame_gutter(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        gutter = editor.query_one(BlameGutter)
        assert not editor.annotate
        assert not gutter.display

        await pilot.press("ctrl+b")
        for _ in range(50):  # blame loads async
            if gutter._blame is not None:
                break
            await pilot.pause(0.05)
        assert editor.annotate
        assert gutter.display
        # a.txt is tracked with two committed lines
        assert set(gutter._blame) == {1, 2}
        assert gutter._blame[1].author == "Test User"
        assert not gutter._blame[1].is_uncommitted

        await pilot.press("ctrl+b")
        await pilot.pause(0.1)
        assert not editor.annotate
        assert not gutter.display


async def test_annotate_flushes_and_marks_uncommitted_lines(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area_of(editor).move_cursor((2, 0))
        await pilot.press("f", "r", "e", "s", "h", "enter")
        assert editor.dirty

        await pilot.press("ctrl+b")
        gutter = editor.query_one(BlameGutter)
        for _ in range(50):
            if gutter._blame is not None:
                break
            await pilot.pause(0.05)
        # the pending edit was saved before blaming, so the new line is
        # covered and flagged as not committed yet
        assert not editor.dirty
        assert (repo / "a.txt").read_text() == "one\nmore\nfresh\n"
        assert gutter._blame[3].is_uncommitted


async def test_annotate_refuses_untracked_file(repo):
    (repo / "new.txt").write_text("hello\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "new.txt")
        editor = await wait_for_editor(view, pilot, repo / "new.txt")

        await pilot.press("ctrl+b")
        for _ in range(50):  # the toggle flips back off when blame errors
            if not editor.annotate:
                break
            await pilot.pause(0.05)
        assert not editor.annotate
        assert not editor.query_one(BlameGutter).display


async def open_markdown(view, pilot, repo, text="# Title\n\nbody\n"):
    (repo / "notes.md").write_text(text)
    view.open_path(repo / "notes.md")
    return await wait_for_editor(view, pilot, repo / "notes.md")


async def test_markdown_view_modes_cycle(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        editor = await open_markdown(view, pilot, repo)
        preview = editor.query_one(".editor-preview")
        assert editor.view_mode == "editor"
        assert not preview.display

        await pilot.press("ctrl+r")  # editor + preview side by side
        await pilot.pause(0.2)
        assert editor.view_mode == "split"
        assert preview.display and area_of(editor).display
        assert editor.query_one(Markdown).source == "# Title\n\nbody\n"
        assert "editor + preview" in str(editor.border_subtitle)

        await pilot.press("ctrl+r")  # preview alone; focus moves to it
        await pilot.pause(0.2)
        assert editor.view_mode == "preview"
        assert preview.display and not area_of(editor).display
        assert app.focused is preview
        assert "preview" in str(editor.border_subtitle)

        await pilot.press("ctrl+r")  # back to the plain editor
        await pilot.pause(0.2)
        assert editor.view_mode == "editor"
        assert not preview.display and area_of(editor).display
        assert app.focused is area_of(editor)
        assert str(editor.border_subtitle) == ""


async def test_markdown_preview_follows_autosave(repo, monkeypatch):
    monkeypatch.setattr(EditorPanel, "AUTOSAVE_DELAY", 0.1)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        editor = await open_markdown(view, pilot, repo)
        await pilot.press("ctrl+r")  # split view
        await pilot.pause(0.2)
        await pilot.press("Z")
        for _ in range(50):  # the preview re-renders when the autosave lands
            if editor.query_one(Markdown).source.startswith("Z"):
                break
            await pilot.pause(0.05)
        assert not editor.dirty
        assert editor.query_one(Markdown).source == "Z# Title\n\nbody\n"


async def test_view_mode_key_only_for_markdown(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        assert editor.check_action("cycle_view", ()) is None
        await pilot.press("ctrl+r")  # a no-op on a non-markdown file
        await pilot.pause(0.1)
        assert editor.view_mode == "editor"
        assert not editor.query_one(".editor-preview").display

        md_editor = await open_markdown(view, pilot, repo)
        assert md_editor.check_action("cycle_view", ()) is True
        assert md_editor.check_action("toggle_annotate", ()) is True
        await pilot.press("ctrl+r", "ctrl+r")  # into preview-only mode
        await pilot.pause(0.2)
        # annotations align with editor lines, so the key hides in preview
        assert md_editor.check_action("toggle_annotate", ()) is None


async def test_rename_off_markdown_resets_view_mode(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        editor = await open_markdown(view, pilot, repo)
        await pilot.press("ctrl+r")
        await pilot.pause(0.2)
        assert editor.view_mode == "split"
        view.rename_path(repo / "notes.md", "notes.txt")
        await pilot.pause(0.2)
        assert editor.path == repo / "notes.txt"
        assert editor.view_mode == "editor"  # nothing to preview anymore
        assert not editor.query_one(".editor-preview").display


# ---- o: open in Explorer from the Local Changes and Log tabs ----------------------


async def changes_table(app, pilot, rows):
    from grove.widgets.changes_list import ChangesListPanel

    await pilot.press("1")
    await pilot.pause(0.5)
    table = app.query_one(ChangesListPanel).query_one(DataTable)
    for _ in range(50):
        if table.row_count == rows:
            break
        await pilot.pause(0.05)
    assert table.row_count == rows
    return table


async def test_o_opens_local_change_in_explorer(repo):
    (repo / "a.txt").write_text("one\nmore\nedited\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await changes_table(app, pilot, rows=1)

        await pilot.press("o")
        await pilot.pause(0.2)
        assert app.query_one(TabbedContent).active == "tab-explorer"
        view = app.query_one(ExplorerView)
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        assert area_of(editor).text == "one\nmore\nedited\n"
        assert app.focused is area_of(editor)


async def test_o_on_deleted_change_stays_put(repo):
    (repo / "a.txt").unlink()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await changes_table(app, pilot, rows=1)

        await pilot.press("o")
        await pilot.pause(0.2)
        assert app.query_one(TabbedContent).active == "tab-local-changes"
        assert subtab_count(app.query_one(ExplorerView)) == 0


async def test_o_opens_commit_file_in_explorer(repo):
    from grove.widgets.commit_graph import CommitGraphPanel

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        graph = app.query_one(CommitGraphPanel).query_one(DataTable)
        for _ in range(50):
            if graph.row_count:
                break
            await pilot.pause(0.05)
        await pilot.pause(0.3)  # details of the merge commit load (file tree: b.txt)
        app.query_one("#files-tree", Tree).focus()
        await pilot.pause()

        await pilot.press("down", "o")
        await pilot.pause(0.2)
        assert app.query_one(TabbedContent).active == "tab-explorer"
        view = app.query_one(ExplorerView)
        editor = await wait_for_editor(view, pilot, repo / "b.txt")
        assert area_of(editor).text == "two\n"
        assert app.focused is area_of(editor)


async def wait_for(pilot, predicate, message):
    for _ in range(50):
        if predicate():
            return
        await pilot.pause(0.05)
    raise AssertionError(message)


async def test_tree_marks_files_with_vcs_status_colors(repo):
    from rich.style import Style

    from grove.ui.theme import status_style

    (repo / "a.txt").write_text("one\nmore\nextra\n")  # modified vs HEAD
    (repo / "new.txt").write_text("hi\n")  # untracked
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        await wait_for(pilot, lambda: tree._vcs_statuses, "statuses never loaded")
        assert tree._vcs_statuses[repo / "a.txt"] == "M"
        assert tree._vcs_statuses[repo / "new.txt"] == "?"
        await wait_for(pilot, lambda: tree.root.children, "tree never populated")

        modified_style = status_style(app.current_theme, "M")
        untracked_style = status_style(app.current_theme, "?")

        def label_styles(name):
            node = next(c for c in tree.root.children if c.data.path.name == name)
            text = tree.render_label(node, Style(), Style())
            return {span.style for span in text.spans}

        # file names carry the Local Changes legend's colors; b.txt is clean
        assert modified_style in label_styles("a.txt")
        assert untracked_style in label_styles("new.txt")
        assert modified_style not in label_styles("b.txt")

        # the focused cursor row drops the tint: modified shares the cursor's
        # exact $primary color, so the name would vanish into the background
        assert tree.has_focus
        node = next(c for c in tree.root.children if c.data.path.name == "a.txt")
        tree.move_cursor(node)
        await pilot.pause()
        assert modified_style not in label_styles("a.txt")


async def test_editor_marks_changed_lines(repo):
    from grove.widgets.editor_panel import ChangeGutter

    # vs HEAD's "one\nmore\n": line 1 modified, line 3 added
    (repo / "a.txt").write_text("one!\nmore\nthird\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        gutter = editor.query_one(ChangeGutter)
        await wait_for(pilot, lambda: gutter._markers, "markers never loaded")
        assert gutter._markers == {1: "M", 3: "A"}
        assert gutter.display

        # a clean file shows no marker gutter at all
        view.open_path(repo / "b.txt")
        editor_b = await wait_for_editor(view, pilot, repo / "b.txt")
        await pilot.pause(0.2)
        assert not editor_b.query_one(ChangeGutter).display


async def test_editor_markers_refresh_after_save(repo):
    from grove.widgets.editor_panel import ChangeGutter

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        gutter = editor.query_one(ChangeGutter)
        await pilot.pause(0.2)
        assert not gutter.display  # clean file: no markers

        await pilot.press("X")  # line 1 becomes "Xone"
        await pilot.press("ctrl+s")  # save ahead of the autosave timer
        await wait_for(pilot, lambda: gutter._markers, "markers never refreshed")
        assert gutter._markers == {1: "M"}
        assert gutter.display


async def test_gutters_align_with_text_rows(repo):
    from grove.widgets.editor_panel import ChangeGutter

    (repo / "a.txt").write_text("one!\nmore\n")  # line 1 modified
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area = area_of(editor)
        gutter = editor.query_one(ChangeGutter)
        await wait_for(pilot, lambda: gutter.display, "markers never loaded")
        await pilot.pause()
        # TextArea draws a tall border, so its first text row sits one row
        # below its widget top — the gutters must render each line's cell on
        # the row where the TextArea actually draws that line
        top = area.content_region.y - gutter.region.y
        assert top == 1  # the border row

        def row_text(widget, y):
            return "".join(segment.text for segment in widget.render_line(y))

        assert "▎" not in row_text(gutter, top - 1)  # the border row stays blank
        assert "▎" in row_text(gutter, top)  # line 1's marker, one row down

        await pilot.press("ctrl+b")  # annotate on — same alignment contract
        blame = editor.query_one(BlameGutter)
        await wait_for(pilot, lambda: blame.display, "blame never loaded")
        await pilot.pause()
        assert row_text(blame, top - 1).strip() == ""
        assert "not committed" in row_text(blame, top)  # line 1 is unsaved-edit blame


async def test_editor_marks_deleted_lines(repo):
    from grove.widgets.editor_panel import ChangeGutter

    (repo / "a.txt").write_text("more\n")  # HEAD's first line deleted
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        gutter = editor.query_one(ChangeGutter)
        await wait_for(pilot, lambda: gutter._markers, "markers never loaded")
        assert gutter._markers == {1: "T"}  # deletion above the first line


async def test_clean_buffer_follows_rollback_on_disk(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("X")
        await pilot.press("ctrl+s")  # save ahead of the autosave timer
        await pilot.pause(0.1)
        assert (repo / "a.txt").read_text() == "Xone\nmore\n"
        assert not editor.dirty

        # a rollback in Local Changes rewrites the file on disk; the Explorer
        # refresh (tab activation or the poll) must reload the clean buffer
        await app.git.rollback_files(["a.txt"])
        view.refresh_tree()
        await wait_for(pilot, lambda: area_of(editor).text == "one\nmore\n",
                       "buffer never followed the rollback")
        assert not editor.dirty
        # the cursor stayed where it was (clamped to the reloaded text)
        assert area_of(editor).selection.end == (0, 1)


async def test_dirty_buffer_survives_disk_change(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        await pilot.press("X")  # dirty — the autosave hasn't fired yet
        (repo / "a.txt").write_text("rewritten outside\n")
        view.refresh_tree()
        await pilot.pause(0.3)
        # the pending edit wins; auto-save will write it back over the change
        assert area_of(editor).text == "Xone\nmore\n"
        assert editor.dirty


async def test_reload_clamps_cursor_to_shorter_file(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area = area_of(editor)
        area.cursor_location = (1, 4)  # end of "more", the last line
        (repo / "a.txt").write_text("x\n")  # shrinks past the cursor
        view.refresh_tree()
        await wait_for(pilot, lambda: area.text == "x\n",
                       "buffer never followed the disk change")
        assert area.selection.end == (1, 0)  # clamped to the trailing line
