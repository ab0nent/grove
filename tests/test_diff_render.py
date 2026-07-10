"""Diff rendering: segments, intraline spans, syntax highlighting, split layout, toggle."""

from textual.widgets import RichLog

from grove.app import GroveApp
from grove.git.diff import Run, hunk_segments, intraline_spans, parse_diff
from grove.widgets.diff_render import DiffRenderer
from grove.widgets.diff_view import DiffPanel
from tests.conftest import git
from tests.test_changes import make_dirty

PY_DIFF = """\
diff --git a/x.py b/x.py
--- a/x.py
+++ b/x.py
@@ -1,4 +1,4 @@
 def compute(value):
-    result = value * 2
+    result = value * 3
     return result
@@ -10,2 +10,3 @@
 tail
+extra = "appended"
"""


def test_hunk_segments_groups_del_add_runs():
    diff = parse_diff(PY_DIFF)
    first, second = diff.hunks
    segments = hunk_segments(first)
    kinds = [type(s).__name__ if isinstance(s, Run) else s.kind for s in segments]
    assert kinds == ["context", "Run", "context"]
    run = segments[1]
    assert len(run.dels) == 1 and len(run.adds) == 1
    add_only = hunk_segments(second)[1]
    assert isinstance(add_only, Run)
    assert add_only.dels == [] and len(add_only.adds) == 1


def test_intraline_spans_similar_and_dissimilar():
    spans = intraline_spans("    result = value * 2", "    result = value * 3")
    assert spans == ([(21, 22)], [(21, 22)])
    assert intraline_spans("completely different", "nothing shared here!!") is None


def test_renderer_applies_syntax_and_emphasis():
    diff = parse_diff(PY_DIFF)
    renderer = DiffRenderer("x.py")
    assert renderer._syntax is not None  # .py resolved to a lexer
    lines = renderer.unified(diff)
    changed = next(line for line in lines if "* 3" in line.plain)
    styles = " ".join(str(span.style) for span in changed.spans)
    assert "on #102317" in styles  # add background
    assert "on #1f3d27" in styles  # intraline emphasis on the changed word
    assert len(changed.spans) > 3  # pygments token spans present


def test_renderer_uses_light_palette_when_requested():
    diff = parse_diff(PY_DIFF)
    lines = DiffRenderer("x.py", dark=False).unified(diff)
    changed = next(line for line in lines if "* 3" in line.plain)
    styles = " ".join(str(span.style) for span in changed.spans)
    assert "on #ecfdf3" in styles
    assert "on #bbf7d0" in styles


def test_renderer_uses_grayscale_palette_for_super_dark():
    diff = parse_diff(PY_DIFF)
    lines = DiffRenderer("x.py", theme_name="Super Dark").unified(diff)
    changed = next(line for line in lines if "* 3" in line.plain)
    styles = " ".join(str(span.style) for span in changed.spans)
    assert "on #171717" in styles
    assert "on #262626" in styles
    assert "#7fb685" not in styles
    assert "#ff7b72" not in styles


def test_renderer_uses_material_palette_when_requested():
    diff = parse_diff(PY_DIFF)
    lines = DiffRenderer("x.py", theme_name="Material").unified(diff)
    changed = next(line for line in lines if "* 3" in line.plain)
    styles = " ".join(str(span.style) for span in changed.spans)
    assert "on #123322" in styles
    assert "on #1f4a32" in styles


def test_renderer_unknown_extension_falls_back_to_plain():
    renderer = DiffRenderer("notes.unknownext")
    assert renderer._syntax is None
    lines = renderer.unified(parse_diff(PY_DIFF))
    assert any("* 3" in line.plain for line in lines)


def test_split_layout_pairs_lines():
    diff = parse_diff(PY_DIFF)
    lines = DiffRenderer("x.py").split(diff, width=120)
    row = next(line for line in lines if "* 2" in line.plain)
    assert "│" in row.plain
    left, right = row.plain.split("│", 1)
    assert "* 2" in left and "* 3" in right
    # add-only line has an empty left column
    added = next(line for line in lines if "appended" in line.plain)
    left, right = added.plain.split("│", 1)
    assert left.strip() == "" and "appended" in right


def test_renderer_marks_selected_hunk_headers():
    diff = parse_diff(PY_DIFF)
    renderer = DiffRenderer("x.py", marked={0}, mark_style="#d97757")
    lines = renderer.unified(diff)
    offsets = renderer.hunk_offsets
    assert lines[offsets[0]].plain.startswith("● ")  # first hunk marked
    assert lines[offsets[1]].plain.startswith("  ")  # second hunk unmarked


def test_renderer_emphasises_the_active_hunk_header():
    diff = parse_diff(PY_DIFF)
    renderer = DiffRenderer("x.py", active=1)
    lines = renderer.unified(diff)
    offsets = renderer.hunk_offsets
    # the active hunk's header bar is emphasised (bold + reverse); others aren't
    assert "reverse" in str(lines[offsets[1]].style)
    assert "reverse" not in str(lines[offsets[0]].style)


def test_renderer_records_hunk_offsets():
    diff = parse_diff(PY_DIFF)
    renderer = DiffRenderer("x.py")
    lines = renderer.unified(diff)
    assert len(renderer.hunk_offsets) == 2
    # hunk headers now carry a leading mark cell (● / two spaces) for partial commits
    assert all(lines[offset].plain.lstrip().startswith("@@") for offset in renderer.hunk_offsets)
    split_lines = renderer.split(diff, width=120)
    assert len(renderer.hunk_offsets) == 2
    assert all(
        split_lines[offset].plain.lstrip().startswith("@@") for offset in renderer.hunk_offsets
    )


async def test_n_p_jump_between_hunks_in_changes_tab(repo):
    # two hunks, each taller than the viewport, so the jump target isn't clamped
    lines = [f"line {i}" for i in range(200)]
    (repo / "big.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "big.txt")
    git(repo, "commit", "-m", "big file")
    for i in list(range(10)) + list(range(100, 200)):
        lines[i] = f"changed {i}"
    (repo / "big.txt").write_text("\n".join(lines) + "\n")
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        panel = app.query_one(DiffPanel)
        for _ in range(50):  # the diff loads async
            if len(panel._hunk_offsets) == 2:
                break
            await pilot.pause(0.1)
        assert len(panel._hunk_offsets) == 2
        log = panel.query_one(RichLog)
        log.focus()
        await pilot.pause(0.1)
        assert log.scroll_offset.y == 0
        await pilot.press("n")
        await pilot.pause(0.1)
        assert log.scroll_offset.y == panel._hunk_offsets[1]
        await pilot.press("p")
        await pilot.pause(0.1)
        assert log.scroll_offset.y == panel._hunk_offsets[0] == 0


async def test_s_toggles_split_mode_in_changes_tab(repo):
    make_dirty(repo)
    app = GroveApp(repo)
    async with app.run_test(size=(160, 48)) as pilot:
        await pilot.pause(0.3)
        await pilot.press("1")
        await pilot.pause(0.6)
        panel = app.query_one(DiffPanel)
        # with the file list focused `s` means Stash, so focus the diff first
        panel.query_one(RichLog).focus()
        await pilot.pause(0.1)
        assert panel.mode == "unified"
        await pilot.press("s")
        await pilot.pause(0.2)
        assert panel.mode == "split"
        await pilot.press("s")
        await pilot.pause(0.2)
        assert panel.mode == "unified"
