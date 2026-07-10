"""Status badges: dirty-file / stash counts on tab labels and the branch strip.

(``tests/test_stash_badges.py`` covers the Stash view's own internals — this file
is about the app-level ambient badges wired through the auto-refresh poll.)
"""

from textual.widgets import Static, TabbedContent

from grove.app import GroveApp
from grove.git.service import GitService
from tests.conftest import git
from tests.test_branch_ops import commit_file
from tests.test_sync_ops import make_origin


def _tab_label(app, tab_id):
    return str(app.query_one(TabbedContent).get_tab(tab_id).label)


def _strip(app):
    return str(app.query_one("#repo-status", Static).render())


# --- git layer -----------------------------------------------------------------


async def test_fingerprint_counts(repo):
    service = GitService(repo)
    _, _, dirty, stashes = await service.fingerprint_counts()
    assert (dirty, stashes) == (0, 0)  # fixture leaves a clean tree

    (repo / "a.txt").write_text("changed\n")
    (repo / "new.txt").write_text("new\n")
    _, _, dirty, stashes = await service.fingerprint_counts()
    assert (dirty, stashes) == (2, 0)  # one modified + one untracked

    git(repo, "stash", "-u")  # stash tracked + untracked → clean tree, one stash
    _, _, dirty, stashes = await service.fingerprint_counts()
    assert (dirty, stashes) == (0, 1)


# --- tab-label badges ----------------------------------------------------------


async def test_dirty_count_badge_appears_and_clears(repo):
    (repo / "a.txt").write_text("changed\n")
    (repo / "new.txt").write_text("new\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()  # baseline poll computes badges inline
        label = _tab_label(app, "tab-local-changes")
        assert "Local Changes (2)" in label

        git(repo, "add", "-A")
        git(repo, "commit", "-m", "commit everything")
        await app._poll_check()
        label = _tab_label(app, "tab-local-changes")
        assert "Local Changes" in label and "(" not in label


async def test_stash_count_badge(repo):
    (repo / "a.txt").write_text("changed\n")
    git(repo, "stash")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()
        assert "Stash (1)" in _tab_label(app, "tab-stash")


# --- branch / ahead-behind strip -----------------------------------------------


async def test_status_strip_shows_branch_and_ahead(repo):
    make_origin(repo)  # main pushed and tracking origin/main, in sync
    commit_file(repo, "n.txt", "local\n", "local work")  # now one commit ahead
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()
        strip = _strip(app)
        assert "main" in strip and "↑1" in strip and "↓" not in strip


async def test_status_strip_detached_head(repo):
    git(repo, "checkout", "--detach", "HEAD")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()
        assert "detached" in _strip(app)


async def test_status_strip_shows_project_name_left_of_branch(repo):
    make_origin(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()
        strip = _strip(app)
        project = repo.resolve().name  # the repo root folder name
        assert project in strip
        # the project name leads, a │ delimiter, then the branch
        assert strip.index(project) < strip.index("│") < strip.index("main")


async def test_status_strip_project_name_shown_when_detached(repo):
    git(repo, "checkout", "--detach", "HEAD")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)):
        await app._poll_check()
        strip = _strip(app)
        project = repo.resolve().name
        assert project in strip and "detached" in strip
        assert strip.index(project) < strip.index("detached")


async def test_repo_root_names_project_from_toplevel(repo):
    # launched from a subdirectory, the project name is still the repo root
    sub = repo / "pkg" / "inner"
    sub.mkdir(parents=True)
    root = await GitService(sub).repo_root()
    assert root.resolve() == repo.resolve()
