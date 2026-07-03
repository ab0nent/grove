import subprocess

import pytest


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env={
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "PATH": "/usr/bin:/bin",
        },
    )


@pytest.fixture()
def repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("one\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    git(tmp_path, "checkout", "-b", "feature/x")
    (tmp_path / "b.txt").write_text("two\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "add b")
    git(tmp_path, "checkout", "main")
    (tmp_path / "a.txt").write_text("one\nmore\n")
    git(tmp_path, "commit", "-am", "edit a")
    git(tmp_path, "merge", "--no-ff", "feature/x", "-m", "merge feature/x")
    git(tmp_path, "tag", "v0.1")
    return tmp_path
