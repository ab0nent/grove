"""Explorer search: tree name filter, Find in Files, and the in-file find bar."""

from textual.widgets import Checkbox, Input, Static, TextArea
from textual.widgets.text_area import Selection

from grove.app import GroveApp
from grove.views.explorer_view import WorkTree
from grove.widgets.explorer_search import (
    EditorSearchBar,
    FindInFilesModal,
    find_in_text,
    match_file_names,
    parse_extensions,
    search_files,
)
from tests.test_explorer import open_explorer, wait_for_editor


# ---- pure helpers ----------------------------------------------------------------------


def test_find_in_text_offsets_and_case():
    text = "One\nmore one\n"
    assert find_in_text(text, "one", case_sensitive=False) == [(0, 0, 3), (1, 5, 8)]
    assert find_in_text(text, "one", case_sensitive=True) == [(1, 5, 8)]
    assert find_in_text(text, "", case_sensitive=False) == []


def test_find_in_text_crlf_lines_keep_columns():
    assert find_in_text("one\r\nmore\r\n", "more", case_sensitive=False) == [(1, 0, 4)]


def test_parse_extensions():
    assert parse_extensions("") is None
    assert parse_extensions("  ,  ") is None
    assert parse_extensions("py, .md *.ts") == {"py", "md", "ts"}


def test_match_file_names_collects_files_and_ancestors(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "alpha.py").write_text("x")
    (tmp_path / "beta.txt").write_text("x")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "alpha.cfg").write_text("x")
    files, dirs, truncated = match_file_names(tmp_path, "ALPHA")
    assert files == {tmp_path / "src" / "pkg" / "alpha.py"}  # .git skipped, case folded
    assert dirs == {tmp_path / "src", tmp_path / "src" / "pkg"}
    assert not truncated


def test_match_file_names_truncates_at_limit(tmp_path):
    for i in range(5):
        (tmp_path / f"file{i}.txt").write_text("x")
    files, _, truncated = match_file_names(tmp_path, "file", limit=3)
    assert len(files) == 3 and truncated


def test_search_files_case_extension_and_skips(tmp_path):
    (tmp_path / "a.py").write_text("needle here\nplain\nNeedle again needle\n")
    (tmp_path / "b.md").write_text("needle\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "c.py").write_text("needle\n")
    (tmp_path / "bin.py").write_bytes(b"\xff\xfeneedle")

    hits, truncated = search_files(tmp_path, "needle", case_sensitive=False,
                                   extensions=None)
    assert {(hit.path.name, hit.line) for hit in hits} == {
        ("a.py", 1), ("a.py", 3), ("b.md", 1),
    }
    assert not truncated
    by_line = {(hit.path.name, hit.line): hit for hit in hits}
    assert by_line[("a.py", 3)].spans == ((0, 6), (13, 19))  # every occurrence

    hits, _ = search_files(tmp_path, "needle", case_sensitive=True,
                           extensions=frozenset({"py"}))
    assert [(hit.path.name, hit.line, hit.spans) for hit in hits] == [
        ("a.py", 1, ((0, 6),)), ("a.py", 3, ((13, 19),)),
    ]


def test_search_files_truncates_at_limit(tmp_path):
    (tmp_path / "a.txt").write_text("x\n" * 10)
    hits, truncated = search_files(tmp_path, "x", case_sensitive=True,
                                   extensions=None, limit=3)
    assert len(hits) == 3 and truncated


# ---- tree name filter --------------------------------------------------------------------


def tree_names(tree):
    return sorted(c.data.path.name for c in tree.root.children if c.data is not None)


async def wait_for(pilot, condition, tries=80):
    for _ in range(tries):
        if condition():
            return
        await pilot.pause(0.05)
    raise AssertionError("condition never became true")


async def test_tree_filter_narrows_then_escape_clears(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        await pilot.press("slash")
        assert isinstance(app.focused, Input) and app.focused.id == "tree-filter"
        await pilot.press("b")
        await wait_for(pilot, lambda: tree_names(tree) == ["b.txt"])
        title = str(view.query_one("#explorer-title", Static).render())
        assert "1 match" in title

        await pilot.press("escape")  # first escape clears the filter…
        await wait_for(pilot, lambda: tree_names(tree) == ["a.txt", "b.txt"])
        assert len(app.screen_stack) == 1  # …and never reached the quit binding
        assert "match" not in str(view.query_one("#explorer-title", Static).render())
        await pilot.press("escape")  # …the second returns to the tree
        await pilot.pause(0.1)
        assert isinstance(app.focused, WorkTree)
        assert len(app.screen_stack) == 1


async def test_tree_filter_expands_to_nested_match(repo):
    (repo / "deep" / "nest").mkdir(parents=True)
    (repo / "deep" / "nest" / "target.py").write_text("x\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        tree = view.query_one(WorkTree)
        view.query_one("#tree-filter", Input).value = "target"

        # the filtered tree hides everything but the match's path, and the
        # levels expand on their own so the match is on screen
        await wait_for(pilot, lambda: tree_names(tree) == ["deep"])
        await wait_for(pilot, lambda: any(
            node.data is not None and node.data.path.name == "target.py"
            for node in walk_nodes(tree.root)
        ))


def walk_nodes(node):
    for child in node.children:
        yield child
        yield from walk_nodes(child)


# ---- find in files -------------------------------------------------------------------------


async def test_find_in_files_opens_match_at_line(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        await pilot.press("f")
        await pilot.pause(0.1)
        modal = app.screen
        assert isinstance(modal, FindInFilesModal)
        await pilot.press("m", "o", "r", "e")
        await wait_for(pilot, lambda: modal._hits)
        assert [(h.path.name, h.line) for h in modal._hits] == [("a.txt", 2)]
        assert "1 matching line in 1 file" in str(
            modal.query_one("#find-count", Static).render()
        )
        await pilot.press("enter")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area = editor.query_one(TextArea)
        assert area.selected_text == "more"
        assert area.selection.start == (1, 0) and area.selection.end == (1, 4)


async def test_find_in_files_case_and_extension_filters(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.find_in_files()
        await pilot.pause(0.1)
        modal = app.screen
        assert isinstance(modal, FindInFilesModal)
        modal.query_one("#find-query", Input).value = "More"
        await wait_for(pilot, lambda: modal._hits)  # insensitive by default

        modal.query_one("#find-case", Checkbox).value = True  # "More" ≠ "more"
        await wait_for(pilot, lambda: not modal._hits)
        assert "No matches" in str(modal.query_one("#find-count", Static).render())

        modal.query_one("#find-case", Checkbox).value = False
        await wait_for(pilot, lambda: modal._hits)
        modal.query_one("#find-ext", Input).value = "py"  # a.txt is not a .py
        await wait_for(pilot, lambda: not modal._hits)
        modal.query_one("#find-ext", Input).value = "txt"
        await wait_for(pilot, lambda: modal._hits)

        await pilot.press("escape")  # cancel opens nothing
        await pilot.pause(0.1)
        assert len(app.screen_stack) == 1
        assert view.active_editor is None


# ---- in-file find bar ------------------------------------------------------------------------


async def test_editor_find_bar_navigation_and_close(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")  # "one\nmore\n"
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area = editor.query_one(TextArea)
        bar = editor.query_one(EditorSearchBar)
        assert not bar.display

        await pilot.press("ctrl+f")
        assert bar.display
        assert app.focused is bar.query_one("#editor-search-input", Input)

        await pilot.press("o")  # matches: "one" at (0,0) and "more" at (1,1)
        await pilot.pause(0.1)
        assert (area.selection.start, area.selection.end) == ((0, 0), (0, 1))
        assert "1/2" in str(bar.query_one("#editor-search-count", Static).render())

        await pilot.press("enter")  # next
        assert (area.selection.start, area.selection.end) == ((1, 1), (1, 2))
        assert "2/2" in str(bar.query_one("#editor-search-count", Static).render())
        await pilot.press("enter")  # wraps around
        assert (area.selection.start, area.selection.end) == ((0, 0), (0, 1))
        await pilot.press("up")  # previous wraps back
        assert (area.selection.start, area.selection.end) == ((1, 1), (1, 2))

        bar.query_one("#editor-search-case", Checkbox).value = True
        await pilot.pause(0.1)
        await pilot.press("O")  # "oO" now matches nothing, selection kept
        await pilot.pause(0.1)
        assert "no matches" in str(
            bar.query_one("#editor-search-count", Static).render()
        )

        await pilot.press("escape")  # closes the bar, back to the editor
        await pilot.pause(0.1)
        assert not bar.display
        assert app.focused is area
        await pilot.press("escape")  # …then the usual leave-to-tree
        await pilot.pause(0.1)
        assert isinstance(app.focused, WorkTree)


async def test_editor_find_bar_prefills_from_selection(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        view = await open_explorer(app, pilot)
        view.open_path(repo / "a.txt")
        editor = await wait_for_editor(view, pilot, repo / "a.txt")
        area = editor.query_one(TextArea)
        area.selection = Selection((1, 0), (1, 4))  # "more"
        await pilot.press("ctrl+f")
        await pilot.pause(0.1)
        bar = editor.query_one(EditorSearchBar)
        assert bar.query_one("#editor-search-input", Input).value == "more"
