"""Generate the README screenshots.

Builds a small throwaway demo repo with realistic history, branches, a stash,
and uncommitted changes, then drives GroveApp headless via the Textual test
pilot and exports one SVG per tab into docs/screenshots/.

    uv run python scripts/screenshots.py

The SVGs render natively on GitHub, so they stay crisp and are diffable.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path

from textual.widgets import DataTable, DirectoryTree

from grove.app import GroveApp
from grove.views.explorer_view import ExplorerView
from grove.widgets.commit_graph import CommitGraphPanel
from grove.widgets.terminal import Terminal

OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
SIZE = (150, 42)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Ada Lovelace",
    "GIT_AUTHOR_EMAIL": "ada@example.com",
    "GIT_COMMITTER_NAME": "Ada Lovelace",
    "GIT_COMMITTER_EMAIL": "ada@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": "/usr/bin:/bin",
}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=GIT_ENV)


def write(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def build_demo_repo(repo: Path) -> None:
    git(repo, "init", "-b", "main")
    write(repo, "README.md", "# orchard\n\nA tiny fruit inventory.\n")
    write(repo, "src/orchard/__init__.py", '"""orchard package."""\n\n__version__ = "0.1.0"\n')
    write(
        repo,
        "src/orchard/inventory.py",
        "from dataclasses import dataclass\n\n\n"
        "@dataclass\nclass Tree:\n    species: str\n    age: int\n\n\n"
        "def total_age(trees):\n    return sum(t.age for t in trees)\n",
    )
    write(repo, "tests/test_inventory.py", "def test_placeholder():\n    assert True\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat: initial orchard inventory")

    write(repo, "src/orchard/inventory.py",
          "from dataclasses import dataclass\n\n\n"
          "@dataclass\nclass Tree:\n    species: str\n    age: int\n\n\n"
          "def total_age(trees):\n    return sum(t.age for t in trees)\n\n\n"
          "def oldest(trees):\n    return max(trees, key=lambda t: t.age)\n")
    git(repo, "commit", "-am", "feat(inventory): add oldest() helper")

    git(repo, "checkout", "-b", "feature/pruning")
    write(repo, "src/orchard/pruning.py",
          "def needs_pruning(tree):\n    return tree.age > 5\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "feat(pruning): flag trees that need pruning")
    write(repo, "tests/test_pruning.py",
          "from orchard.pruning import needs_pruning\n\n\n"
          "def test_needs_pruning():\n    assert needs_pruning.__name__ == 'needs_pruning'\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test(pruning): cover needs_pruning")

    git(repo, "checkout", "main")
    write(repo, "docs/guide.md", "# Guide\n\nHow to use the orchard inventory.\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "docs: add usage guide")
    git(repo, "merge", "--no-ff", "feature/pruning", "-m", "merge: pruning feature")
    git(repo, "tag", "v0.2.0")

    # Two stashes so the Stash tab has content.
    write(repo, "src/orchard/inventory.py",
          "from dataclasses import dataclass\n\n\n"
          "@dataclass\nclass Tree:\n    species: str\n    age: int\n    healthy: bool = True\n\n\n"
          "def total_age(trees):\n    return sum(t.age for t in trees)\n\n\n"
          "def oldest(trees):\n    return max(trees, key=lambda t: t.age)\n")
    git(repo, "stash", "push", "-m", "WIP: track tree health")
    write(repo, "tests/test_inventory.py",
          "from orchard.inventory import Tree, total_age\n\n\n"
          "def test_total_age():\n    assert total_age([Tree('oak', 4), Tree('elm', 6)]) == 10\n")
    git(repo, "stash", "push", "-m", "WIP: real inventory test")

    # Uncommitted working-tree changes so Local Changes has content.
    write(repo, "README.md", "# orchard\n\nA tiny fruit inventory, now with pruning.\n")
    write(repo, "src/orchard/harvest.py",
          "def ready_to_harvest(tree):\n    return tree.age >= 3\n")
    write(repo, "docs/guide.md",
          "# Guide\n\nHow to use the orchard inventory.\n\n## Pruning\n\nRun the pruner yearly.\n")


async def shoot(repo: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    app = GroveApp(repo)
    async with app.run_test(size=SIZE) as pilot:
        # Log (startup tab) — wait for the commit graph to populate.
        table = app.query_one(CommitGraphPanel).query_one(DataTable)
        for _ in range(60):
            if table.row_count:
                break
            await pilot.pause(0.05)
        await pilot.pause(0.5)
        app.save_screenshot("log.svg", path=str(OUT))

        app.action_show_tab("tab-local-changes")
        await pilot.pause(0.6)
        app.save_screenshot("local-changes.svg", path=str(OUT))

        app.action_show_tab("tab-explorer")
        tree = app.query_one(DirectoryTree)
        for _ in range(40):
            if tree.root.children:
                break
            await pilot.pause(0.05)
        # Expand the src/orchard subtree so the tree shows nesting, and open a
        # source file so the editor shows syntax-highlighted code.
        src = next(n for n in tree.root.children if str(n.label).strip().startswith("src"))
        src.expand()
        await pilot.pause(0.3)
        for node in src.children:
            node.expand()
        explorer = app.query_one(ExplorerView)
        explorer.open_path(repo / "src" / "orchard" / "inventory.py")
        await pilot.pause(1.0)  # let the editor's blame/change-gutter workers settle
        app.save_screenshot("explorer.svg", path=str(OUT))

        # Terminal — open a session and type a couple of git commands so the
        # shell has real output on screen.
        app.action_show_tab("tab-terminal")
        await pilot.pause(0.4)
        term = app.query_one(Terminal)
        for _ in range(40):
            if term.session is not None:
                break
            await pilot.pause(0.05)
        await pilot.pause(0.6)  # let the shell print its first prompt
        term.session.write(b"git status -sb\n")
        await pilot.pause(0.6)
        term.session.write(b"git log --oneline -5\n")
        await pilot.pause(0.8)
        app.save_screenshot("terminal.svg", path=str(OUT))

        app.action_show_tab("tab-stash")
        await pilot.pause(0.7)
        app.save_screenshot("stash.svg", path=str(OUT))

        app.action_show_tab("tab-ai")
        await pilot.pause(0.8)  # let the (failing) health check resolve
        app.save_screenshot("ai.svg", path=str(OUT))


def main() -> None:
    os.environ["SHELL"] = "/bin/bash"  # a clean shell, not the user's configured one
    os.environ["BASH_SILENCE_DEPRECATION_WARNING"] = "1"  # hide macOS's zsh banner
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "orchard"  # the dir name becomes the Explorer's root label
        repo.mkdir()
        build_demo_repo(repo)
        asyncio.run(shoot(repo))
    for svg in sorted(OUT.glob("*.svg")):
        print(f"wrote {svg.relative_to(OUT.parent.parent)}")


if __name__ == "__main__":
    main()
