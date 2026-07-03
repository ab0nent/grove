"""Subjects re-truncate when the terminal is resized."""

from textual.widgets import DataTable

from grove.app import GroveApp
from grove.widgets.commit_graph import CommitGraphPanel
from tests.conftest import git


async def test_subjects_retruncate_on_resize(repo):
    (repo / "x.txt").write_text("x\n")
    git(repo, "add", "x.txt")
    git(
        repo,
        "commit",
        "-m",
        "a very long subject line that will definitely get truncated on a narrow terminal yes",
    )
    app = GroveApp(repo)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("2")  # the app starts on Local Changes; show the Log tab
        await pilot.pause(0.2)
        panel = app.query_one(CommitGraphPanel)
        table = panel.query_one(DataTable)
        for _ in range(60):
            if table.row_count == 5:
                break
            await pilot.pause(0.05)

        def subject_text() -> str:
            return str(table.get_row_at(0)[1])

        narrow = subject_text()
        assert narrow.endswith("…")  # truncated at 120 cols

        await pilot.resize_terminal(340, 40)  # graph panel is 46% of the terminal
        await pilot.pause(0.6)  # debounce is 0.25s
        wide = subject_text()
        assert wide.endswith("yes")  # full subject now fits
        assert len(wide) > len(narrow)
        assert table.cursor_row == 0  # cursor preserved through the rebuild

        await pilot.resize_terminal(100, 40)
        await pilot.pause(0.6)
        assert subject_text().endswith("…")
