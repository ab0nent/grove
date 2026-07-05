"""Blame annotations: porcelain parser, service, renderer gutter, and the 'a' toggle."""

from datetime import datetime, timedelta, timezone

from grove.app import GroveApp
from grove.git.blame import parse_blame
from grove.git.diff import parse_diff
from grove.git.models import BlameLine
from grove.git.service import GitService
from grove.widgets.diff_render import DiffRenderer
from grove.widgets.diff_view import DiffPanel
from tests.test_changes import make_dirty

SHA_A = "a" * 40
UNCOMMITTED = "0" * 40

PORCELAIN = f"""\
{SHA_A} 1 1 1
author Alice
author-mail <a@x.io>
author-time 1751500000
author-tz +0000
summary initial
filename a.txt
\tone
{UNCOMMITTED} 2 2 1
author Not Committed Yet
author-time 1751600000
summary WIP
filename a.txt
\ttwo
"""


def test_parse_blame_lines_and_uncommitted_marker():
    blame = parse_blame(PORCELAIN)
    assert blame[1] == BlameLine(
        SHA_A, "Alice", datetime.fromtimestamp(1751500000, timezone.utc)
    )
    assert not blame[1].is_uncommitted
    assert blame[2].is_uncommitted
    # no author-tz on the uncommitted record: date falls back to naive local time
    assert blame[2].authored_at.tzinfo is None


def test_parse_blame_dates_in_author_timezone():
    # the author's zone (+0530), not the viewer's, determines the wall time
    porcelain = PORCELAIN.replace("author-tz +0000", "author-tz +0530")
    blame = parse_blame(porcelain)
    assert blame[1].authored_at.utcoffset() == timedelta(hours=5, minutes=30)
    expected = datetime.fromtimestamp(
        1751500000, timezone(timedelta(hours=5, minutes=30))
    )
    assert blame[1].authored_at == expected


def test_parse_blame_sha256_headers():
    # a repo with objectFormat=sha256 emits 64-hex shas in the porcelain headers
    porcelain = PORCELAIN.replace(SHA_A, "b" * 64).replace(UNCOMMITTED, "0" * 64)
    blame = parse_blame(porcelain)
    assert blame[1].sha == "b" * 64
    assert not blame[1].is_uncommitted
    assert blame[2].is_uncommitted


async def test_service_blame_worktree_and_rev(repo):
    service = GitService(repo)
    (repo / "a.txt").write_text("one\nmore\nnew line\n")

    worktree = await service.blame("a.txt")
    assert len(worktree) == 3
    assert worktree[1].author == "Test User"
    assert worktree[3].is_uncommitted  # the fresh, uncommitted line

    root_sha = (await service.log())[-1].sha
    at_root = await service.blame("a.txt", rev=root_sha)
    assert len(at_root) == 1
    assert at_root[1].sha == root_sha


DIFF = """\
--- a/a.txt
+++ b/a.txt
@@ -1,2 +1,3 @@
 one
-two
+2
"""


def test_renderer_annotation_gutter():
    blame = {
        1: BlameLine(SHA_A, "Alice Cooper-Longname", datetime(2026, 5, 26)),
        2: BlameLine(UNCOMMITTED, "Not Committed Yet", datetime(2026, 7, 3)),
    }
    renderer = DiffRenderer("a.txt", blame=blame)
    lines = renderer.unified(parse_diff(DIFF))
    context = next(line for line in lines if "one" in line.plain)
    # author column fits the longest name, capped at 20 chars
    assert context.plain.startswith(f"26.05.26 Alice Cooper-Longnam {SHA_A[:7]}")
    deleted = next(line for line in lines if "two" in line.plain)
    assert deleted.plain.startswith(" " * renderer.annotation_width)  # no new-side line: blank
    added = next(line for line in lines if line.plain.lstrip().startswith("not committed yet"))
    assert "2" in added.plain
    # without blame there is no gutter at all
    plain = DiffRenderer("a.txt").unified(parse_diff(DIFF))
    assert next(line for line in plain if "one" in line.plain).plain.startswith(" ")
    assert "26.05.26" not in plain[1].plain


async def test_a_toggles_annotations_in_changes_tab(repo):
    make_dirty(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.6)
        panel = app.query_one(DiffPanel)
        assert not panel.annotate

        await pilot.press("a")
        for _ in range(50):  # blame loads async
            if panel._blame is not None:
                break
            await pilot.pause(0.05)
        assert panel.annotate
        assert panel._blame  # a.txt is tracked: blame resolved

        await pilot.press("a")
        await pilot.pause(0.2)
        assert not panel.annotate
