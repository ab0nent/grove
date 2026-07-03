from datetime import datetime

from grove.git.graph import GraphBuilder
from grove.git.models import Commit


def commit(sha: str, *parents: str) -> Commit:
    return Commit(
        sha=sha,
        parents=parents,
        author_name="Test",
        author_email="test@example.com",
        authored_at=datetime(2026, 1, 1),
        refs=(),
        subject=f"commit {sha}",
    )


def test_linear_history_stays_in_lane_zero():
    rows = GraphBuilder().add([commit("c", "b"), commit("b", "a"), commit("a")])
    assert [r.lane for r in rows] == [0, 0, 0]
    assert all(r.width == 1 for r in rows)
    assert all(not r.opened and not r.closed for r in rows)
    # root commit has no line below
    assert rows[-1].below == (False,)


def test_merge_opens_lane_and_fork_point_closes_it():
    # a merges b and c; both branched from d
    rows = GraphBuilder().add(
        [commit("a", "b", "c"), commit("b", "d"), commit("c", "d"), commit("d")]
    )
    a, b, c, d = rows
    assert a.lane == 0
    assert a.opened == (1,)  # second parent gets lane 1
    assert b.lane == 0
    assert c.lane == 1
    assert d.lane == 0
    assert d.closed == (1,)  # branch lane converges back at the fork point
    assert d.width == 2


def test_merge_into_existing_lane_does_not_allocate():
    # by the time a(b, d) is placed, lane 1 (after placing c) already waits for d
    rows = GraphBuilder().add(
        [
            commit("x", "a", "c"),
            commit("c", "d"),
            commit("a", "b", "d"),
            commit("b", "d"),
            commit("d"),
        ]
    )
    a = rows[2]
    assert a.lane == 0
    assert a.opened == (1,)  # reused lane 1 (already waiting for d), no lane 2
    assert all(r.width <= 2 for r in rows)


def test_independent_roots_get_separate_lanes():
    rows = GraphBuilder().add(
        [commit("x", "e"), commit("y", "f"), commit("e"), commit("f")]
    )
    assert [r.lane for r in rows] == [0, 1, 0, 1]


def test_chunked_feed_matches_single_feed():
    commits = [
        commit("a", "b", "c"),
        commit("b", "d"),
        commit("c", "d"),
        commit("d", "e"),
        commit("e"),
    ]
    single = GraphBuilder().add(commits)
    builder = GraphBuilder()
    chunked = builder.add(commits[:2]) + builder.add(commits[2:])
    assert single == chunked


def test_wide_graphs_are_capped_in_rendering():
    from grove.widgets.commit_graph import GRAPH_MAX_COLUMNS, render_graph_cell

    # 40 independent roots → 40 lanes; the last tip's node sits at lane 39
    tips = [commit(f"t{i}", f"r{i}") for i in range(40)]
    roots = [commit(f"r{i}") for i in range(40)]
    rows = GraphBuilder().add(tips + roots)
    wide = rows[39]
    assert wide.lane == 39
    cell = render_graph_cell(wide)
    assert len(cell.plain) <= GRAPH_MAX_COLUMNS
    assert "»" in cell.plain
    assert cell.plain.endswith("●")  # clipped node stays visible
    # root r0: node at lane 0, but 39 other lanes still active → clipped, no dot suffix
    narrow = render_graph_cell(rows[40])
    assert rows[40].lane == 0 and rows[40].width == 40
    assert narrow.plain.endswith("»")
    assert narrow.plain.startswith("●")


def test_lane_is_freed_and_reused_after_close():
    rows = GraphBuilder().add(
        [
            commit("m1", "a", "b"),
            commit("a", "c"),
            commit("b", "c"),
            commit("c", "m2"),  # lane 1 closes here
            commit("m2", "d", "e"),  # second parent should reuse lane 1
            commit("d", "f"),
            commit("e", "f"),
            commit("f"),
        ]
    )
    m2 = rows[4]
    assert m2.opened == (1,)
    assert max(r.width for r in rows) == 2
