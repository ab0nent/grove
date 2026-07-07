"""Headless end-to-end tests of the Textual app via the test pilot."""

import subprocess

from textual.widgets import DataTable, Static, TabbedContent, Tree

from grove.app import GroveApp
from grove.config import GroveConfig
from grove.widgets.branch_tree import BranchTreePanel
from grove.widgets.commit_details import CommitDetailsPanel
from grove.widgets.commit_graph import CommitGraphPanel


async def wait_for_rows(pilot, table):
    for _ in range(50):
        if table.row_count:
            return
        await pilot.pause(0.05)
    raise AssertionError("commit table never populated")


async def test_log_view_populates(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        assert app.query_one(TabbedContent).active == "tab-log"  # the startup tab
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        assert table.row_count == 4

        # details panel follows the auto-selected first commit (the merge)
        await pilot.pause(0.2)
        meta = app.query_one("#commit-meta", Static)
        assert "merge feature/x" in str(meta.render())

        # branch tree contains grouped local branches and tags
        tree = app.query_one(BranchTreePanel).query_one(Tree)
        labels = collect_labels(tree.root)
        assert "HEAD  → main" in labels  # current branch surfaced on the HEAD leaf
        panel = app.query_one(BranchTreePanel)
        assert str(panel.border_title) == "Branches"
        assert any(label.startswith("LOCAL") for label in labels)
        assert not any(label.startswith("REMOTE") for label in labels)  # no remotes in fixture
        assert "feature/" in labels  # grouping folder for feature/x


def collect_labels(node, out=None):
    if out is None:
        out = []
    out.append(str(node.label).replace(" ✦", ""))
    for child in node.children:
        collect_labels(child, out)
    return out


async def test_branch_selection_filters_log(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        graph = app.query_one(CommitGraphPanel)
        table = graph.query_one(DataTable)
        await wait_for_rows(pilot, table)

        graph.set_ref("feature/x")
        await pilot.pause(0.3)
        assert table.row_count == 2  # initial + add b
        assert graph.border_title == "Log: feature/x"


def find_node(node, data):
    if node.data == data:
        return node
    for child in node.children:
        found = find_node(child, data)
        if found is not None:
            return found
    return None


async def reveal(pilot, tree, node):
    parent = node.parent
    while parent is not None:
        parent.expand()
        parent = parent.parent
    await pilot.pause()  # let the tree re-lay out the newly visible lines
    tree.move_cursor(node)
    await pilot.pause()


def current_branch(repo):
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


async def test_checkout_switches_branch(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        node = find_node(tree.root, "feature/x")
        assert node is not None
        await reveal(pilot, tree, node)
        panel.action_checkout()
        for _ in range(50):
            if current_branch(repo) == "feature/x":
                break
            await pilot.pause(0.05)
        assert current_branch(repo) == "feature/x"


async def test_enter_on_local_branch_checks_out(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        node = find_node(tree.root, "feature/x")
        assert node is not None
        await reveal(pilot, tree, node)
        tree.focus()
        await pilot.pause()
        await pilot.press("enter")
        for _ in range(50):
            if current_branch(repo) == "feature/x":
                break
            await pilot.pause(0.05)
        assert current_branch(repo) == "feature/x"


async def test_enter_on_section_toggles_instead_of_checking_out(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        section = next(c for c in tree.root.children if str(c.label).startswith("LOCAL"))
        assert section.is_expanded
        tree.move_cursor(section)
        tree.focus()
        await pilot.pause()
        await pilot.press("enter")  # the priority binding must still toggle sections
        await pilot.pause(0.2)
        assert not section.is_expanded
        assert current_branch(repo) == "main"


async def test_checkout_rejects_tag_and_head_nodes(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        panel = app.query_one(BranchTreePanel)
        tree = panel.query_one(Tree)
        # tags are not checkout-able (would detach HEAD); HEAD leaf is not a branch
        for data in ("v0.1", "HEAD"):
            node = find_node(tree.root, data)
            assert node is not None
            await reveal(pilot, tree, node)
            panel.action_checkout()
            await pilot.pause(0.2)
            assert current_branch(repo) == "main"


async def test_details_show_changed_files(repo):
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        await pilot.pause(0.2)
        files_tree = app.query_one(CommitDetailsPanel).query_one("#files-tree", Tree)
        labels = collect_labels(files_tree.root)
        assert any("b.txt" in label for label in labels)  # merge vs first parent adds b.txt


async def test_details_show_head_arrow_when_current_branch_shares_commit(repo):
    subprocess.run(
        ["git", "-C", str(repo), "checkout", "-b", "DD/test-branch-1"],
        check=True,
        capture_output=True,
    )
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        await pilot.pause(0.2)
        meta = str(app.query_one("#commit-meta", Static).render())
        assert "HEAD -> DD/test-branch-1" in meta
        assert "HEAD, DD/test-branch-1" not in meta
        assert "main" in meta


async def test_theme_toggle_persists_choice(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    GroveConfig(theme="textual-dark").save()
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        assert set(app.available_themes) == {
            "grove-zinc-dark",
            "grove-zinc-light",
            "Dracula",
            "Super Dark",
            "Material",
        }
        assert app.theme == "Material"
        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)
        assert app.theme == "grove-zinc-dark"
        assert GroveConfig.load().theme == "grove-zinc-dark"
        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)
        assert app.theme == "grove-zinc-light"
        assert GroveConfig.load().theme == "grove-zinc-light"
        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)
        assert app.theme == "Dracula"
        assert GroveConfig.load().theme == "Dracula"
        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)
        assert app.theme == "Super Dark"
        assert GroveConfig.load().theme == "Super Dark"
        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)
        assert app.theme == "Material"


async def test_theme_assignment_persists_choice(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        app.theme = "Super Dark"
        await pilot.pause()
        assert GroveConfig.load().theme == "Super Dark"


async def test_theme_toggle_rerenders_local_changes_diff(repo, monkeypatch, tmp_path):
    from textual.widgets import RichLog

    from grove.widgets.diff_view import DiffPanel
    from tests.test_changes import make_dirty

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    make_dirty(repo)
    app = GroveApp(repo)

    def log_styles(log: RichLog) -> list[str]:
        return [
            str(segment.style)
            for line in log.lines
            for segment in line._segments
        ]

    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.press("1")
        panel = app.query_one(DiffPanel)
        log = panel.query_one(RichLog)
        for _ in range(50):
            if log.lines:
                break
            await pilot.pause(0.05)
        assert any("on #123322" in style for style in log_styles(log))

        await pilot.press("ctrl+shift+l")
        await pilot.pause(0.1)

        assert any("on #102317" in style for style in log_styles(log))
        assert not any("on #123322" in style for style in log_styles(log))


async def test_quit_asks_for_confirmation(repo):
    from grove.widgets.confirm_modal import ConfirmModal

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)

        # q opens the confirmation instead of quitting; escape stays in the app
        await pilot.press("q")
        assert isinstance(app.screen, ConfirmModal)
        # a second q must not stack another modal on top
        await pilot.press("q")
        assert len(app.screen_stack) == 2
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmModal)
        assert app.is_running

        # escape at the top level asks the same question; enter confirms and quits
        await pilot.press("escape")
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("enter")
        await pilot.pause()
        assert app._exit


async def test_quit_corner_control_asks_for_confirmation(repo):
    from grove.widgets.confirm_modal import ConfirmModal

    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        await wait_for_rows(pilot, table)
        await pilot.click("#quit-corner", offset=(1, 0))  # hit the ✕ glyph
        await pilot.pause()
        assert isinstance(app.screen, ConfirmModal)
        await pilot.press("escape")


def test_main_exits_cleanly_without_git(monkeypatch, tmp_path, capsys):
    from grove.app import main

    monkeypatch.setattr("sys.argv", ["grove", str(tmp_path)])
    monkeypatch.setenv("PATH", str(tmp_path))  # no git anywhere on PATH
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("main() should exit when git is missing")
    assert "git executable not found" in capsys.readouterr().err


def test_main_version_flag_exits_cleanly(monkeypatch, capsys):
    from grove.app import main

    monkeypatch.setattr("sys.argv", ["grove", "--version"])
    try:
        main()
    except SystemExit as exc:
        assert not exc.code  # argparse exits 0 for --version
    else:
        raise AssertionError("main() should exit after --version")
    assert capsys.readouterr().out.startswith("grove ")


def test_main_exits_cleanly_outside_repo(monkeypatch, tmp_path, capsys):
    from grove.app import main

    monkeypatch.setattr("sys.argv", ["grove", str(tmp_path)])
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("main() should exit outside a git repository")
    assert "not a git repository" in capsys.readouterr().err


async def test_auto_fetch_worker_runs_fetch_prune(repo):
    app = GroveApp(repo)
    calls = 0

    async def fake_fetch_prune():
        nonlocal calls
        calls += 1
        return ""

    async with app.run_test(size=(160, 48)):
        app.git.fetch_prune = fake_fetch_prune
        await app._auto_fetch().wait()
        assert calls == 1


async def test_auto_fetch_skips_offline_errors(repo):
    # a background fetch that can't reach the remote is swallowed, not raised
    from grove.git.service import GitError

    app = GroveApp(repo)

    async def failing_fetch_prune():
        raise GitError(("fetch", "--prune"), 1, "could not read from remote")

    async with app.run_test(size=(160, 48)):
        app.git.fetch_prune = failing_fetch_prune
        await app._auto_fetch().wait()  # does not raise
        assert app.is_running
