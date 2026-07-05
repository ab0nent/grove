from datetime import datetime, timedelta

from grove.git.linediff import parse_line_markers
from grove.git.log import FIELD_SEP, LOG_FORMAT, parse_log, parse_name_status
from grove.git.refs import parse_refs


def log_record(sha, parents, name, email, authored, refs, subject):
    return FIELD_SEP.join([sha, parents, name, email, authored, refs, subject])


def test_log_format_has_seven_fields():
    assert LOG_FORMAT.count(FIELD_SEP) == 6


def test_parse_log_basic_and_merge():
    output = "\x00".join(
        [
            log_record("aaa", "bbb ccc", "Alice", "a@x.io", "2025-07-03T01:46:40+02:00", "HEAD -> main, origin/main", "merge it"),
            log_record("bbb", "ddd", "Bob", "b@x.io", "2025-07-01T22:00:00+02:00", "", "fix thing"),
            log_record("ddd", "", "Bob", "b@x.io", "2025-06-30T22:13:20+05:30", "tag: v1.0", "initial"),
        ]
    )
    commits = parse_log(output)
    assert len(commits) == 3
    merge, fix, root = commits
    assert merge.parents == ("bbb", "ccc")
    assert merge.is_merge
    assert merge.refs == ("HEAD", "main", "origin/main")
    assert fix.parents == ("ddd",)
    assert fix.refs == ()
    assert root.parents == ()
    assert root.refs == ("v1.0",)
    # %aI carries the author's UTC offset: dates render in the authored zone
    assert root.authored_at == datetime.fromisoformat("2025-06-30T22:13:20+05:30")
    assert root.authored_at.utcoffset() == timedelta(hours=5, minutes=30)
    assert root.authored_at.strftime("%H:%M") == "22:13"


def test_parse_log_subject_may_contain_separator_lookalikes():
    output = log_record("aaa", "", "A", "a@x.io", "2025-06-30T18:43:20+02:00", "", "feat: a, b -> c\tdone")
    assert parse_log(output)[0].subject == "feat: a, b -> c\tdone"


def test_parse_log_empty_output():
    assert parse_log("") == []


def test_parse_name_status_with_rename():
    output = "\x00".join(["M", "src/app.py", "A", "src/new.py", "R100", "old/name.py", "new/name.py", ""])
    changes = parse_name_status(output)
    assert [(c.status, c.path, c.old_path) for c in changes] == [
        ("M", "src/app.py", None),
        ("A", "src/new.py", None),
        ("R", "new/name.py", "old/name.py"),
    ]


def test_parse_name_status_skips_root_sha_prefix():
    sha = "a" * 40
    output = "\x00".join([f"{sha}\n", "A", "README.md", ""])
    changes = parse_name_status(output, skip_sha=sha)
    assert [(c.status, c.path) for c in changes] == [("A", "README.md")]


def test_parse_refs_kinds_and_head():
    output = "\n".join(
        [
            "refs/heads/develop\tdevelop\t" + "a" * 40 + "\t*",
            "refs/heads/bugfix/COSP-1\tbugfix/COSP-1\t" + "b" * 40 + "\t",
            # git shortens the symbolic origin/HEAD to just "origin"; only the
            # %(symref) column (pointing at its target) identifies it
            "refs/remotes/origin/HEAD\torigin\t" + "c" * 40 + "\t\t\t\trefs/remotes/origin/develop",
            "refs/remotes/origin/develop\torigin/develop\t" + "c" * 40 + "\t",
            "refs/tags/v1.0\tv1.0\t" + "d" * 40 + "\t",
        ]
    )
    refs = parse_refs(output)
    assert [(r.name, r.kind, r.is_head) for r in refs] == [
        ("develop", "local", True),
        ("bugfix/COSP-1", "local", False),
        ("origin/develop", "remote", False),  # origin/HEAD filtered out
        ("v1.0", "tag", False),
    ]


def test_parse_line_markers_added_modified_deleted():
    diff = "\n".join(
        [
            "diff --git a/f.txt b/f.txt",
            "--- a/f.txt",
            "+++ b/f.txt",
            "@@ -1 +1 @@",          # line 1 modified (counts omitted = 1)
            "-one",
            "+one!",
            "@@ -3,0 +4,2 @@",      # two lines added at 4-5
            "+four",
            "+five",
            "@@ -7,2 +8,0 @@",      # lines deleted below new line 8
            "-seven",
            "-eight",
        ]
    )
    assert parse_line_markers(diff) == {1: "M", 4: "A", 5: "A", 8: "D"}


def test_parse_line_markers_deletion_at_top_marks_first_line():
    diff = "@@ -1,2 +0,0 @@\n-one\n-two\n"
    assert parse_line_markers(diff) == {1: "T"}


def test_parse_line_markers_empty_diff():
    assert parse_line_markers("") == {}
