"""Right pane: changed files tree + commit metadata for the selected commit."""

from __future__ import annotations

import asyncio

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import Static, Tree

from grove.git.models import Commit, FileChange
from grove.git.service import GitError, GitService
from grove.ui import theme
from grove.widgets.ai_summary_card import AISummaryCard
from grove.widgets.diff_screen import CommitDiffScreen
from grove.widgets.history_screen import FileHistoryScreen

STATUS_STYLES = {
    "A": theme.GREEN,
    "M": theme.BLUE,
    "D": "dim strike",
    "R": theme.CYAN,
    "C": theme.CYAN,
    "T": theme.BLUE,
    "?": theme.YELLOW,  # untracked-at-stash-time files in the Stash tab
}


def build_file_tree(files: list[FileChange]) -> dict:
    """Nested dict from paths: dict = directory, FileChange = leaf."""
    root: dict = {}
    for change in files:
        parts = change.path.split("/")
        node = root
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = node[part] = {}
            node = child
        node[parts[-1]] = change
    return compress(root)


def compress(node: dict) -> dict:
    """Collapse single-child directory chains: a/b/c like JetBrains does."""
    result: dict = {}
    for name, child in node.items():
        if isinstance(child, dict):
            child = compress(child)
            while len(child) == 1 and isinstance(next(iter(child.values())), dict):
                inner_name, inner = next(iter(child.items()))
                name = f"{name}/{inner_name}"
                child = inner
        result[name] = child
    return result


def count_files(node: dict) -> int:
    return sum(count_files(v) if isinstance(v, dict) else 1 for v in node.values())


class CommitDetailsPanel(Vertical):
    BINDINGS = [
        Binding("d", "open_diff", "Diff",
                tooltip="Open the selected file's diff in a modal"),
        Binding("h", "file_history", "History",
                tooltip="Show the selected file's commit history"),
        Binding("o", "open_in_explorer", "Explorer",
                tooltip="Open the selected file, as it is on disk now, "
                "in the Explorer tab's editor"),
        Binding("g", "summarize", "[AI] Summarize",
                tooltip="Summarize this commit with AI"),
    ]

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._commit: Commit | None = None
        self._summaries: dict[str, str] = {}  # AI commit summaries, cached by sha

    def compose(self) -> ComposeResult:
        tree: Tree = Tree("Files", id="files-tree")
        tree.show_root = False
        yield tree
        with VerticalScroll(id="commit-meta-scroll"):
            yield Static(id="commit-meta")
        yield AISummaryCard()

    def on_mount(self) -> None:
        self.border_title = "Commit Details"

    def show_commit(self, commit: Commit) -> None:
        self._commit = commit
        self._load(commit)

    def _cursor_change(self) -> FileChange | None:
        node = self.query_one("#files-tree", Tree).cursor_node
        return node.data if node is not None and isinstance(node.data, FileChange) else None

    def _open_diff(self) -> None:
        change = self._cursor_change()
        if change is not None and self._commit is not None:
            self.app.push_screen(CommitDiffScreen(self.git, self._commit, change))

    def action_open_diff(self) -> None:
        self._open_diff()

    def on_click(self, event: events.Click) -> None:
        # single click only moves the tree cursor; double click opens the diff
        tree = self.query_one("#files-tree", Tree)
        if event.chain == 2 and tree.region.contains(*event.screen_offset):
            event.stop()
            self._open_diff()

    def action_file_history(self) -> None:
        change = self._cursor_change()
        if change is not None:
            self.app.push_screen(FileHistoryScreen(self.git, change.path))

    def action_open_in_explorer(self) -> None:
        change = self._cursor_change()
        if change is None:
            return
        target = self.git.repo_path / change.path
        if not target.is_file():  # deleted since (or by) this commit — nothing to open
            self.notify(f"{change.path} is not in the working tree", timeout=3)
            return
        self.app.open_in_explorer(target)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """d/h/o act on the file under the tree cursor, so they hide on
        directories and before a commit loads — the highlight handler and
        _load call refresh_bindings()."""
        if action == "summarize":
            if not self.app.ai_available:
                return None  # hide the footer key while AI is off
            return (self._commit is not None) or None
        if action in ("open_diff", "file_history", "open_in_explorer"):
            try:
                change = self._cursor_change()
            except NoMatches:
                return None  # children not composed yet
            if change is None:
                return None  # cursor on a directory, or nothing loaded yet
            if action == "open_diff" and self._commit is None:
                return None
            if action == "open_in_explorer" and change.status == "D":
                return None  # deleted by this commit — nothing on disk to open
        return True

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        # d/h/o follow the cursor (file leaf vs directory) — gates only
        # re-evaluate on an explicit refresh
        self.screen.refresh_bindings()

    def action_summarize(self) -> None:
        if not self.app.ai_available:
            self.notify("Enable AI in the AI tab first", timeout=3)
            return
        if self._commit is None:
            return
        cached = self._summaries.get(self._commit.sha)
        if cached is not None:
            # already summarized: reopen the card with the cached text, no request
            card = self.query_one(AISummaryCard)
            card.show(card.start(self._card_title(self._commit), ""), cached)
            return
        self._summarize(self._commit)

    @staticmethod
    def _card_title(commit: Commit) -> str:
        return f"{commit.short_sha} {commit.subject}"

    @work(exclusive=True, group="ai-commit-summary")
    async def _summarize(self, commit: Commit) -> None:
        from grove.ai import AIError

        card = self.query_one(AISummaryCard)
        token = card.start(self._card_title(commit), "[AI] Summarizing commit")
        try:
            diff = await self.git.commit_diff(commit)
            subject = (await self.git.commit_message(commit.sha)).splitlines()[:1]
            summary = await self.app.ai.summarize_commit(subject[0] if subject else "", diff)
        except (GitError, AIError) as error:
            card.cancel(token)
            self.notify(str(error), severity="error", title="AI")
            return
        self._summaries[commit.sha] = summary
        card.show(token, summary)

    @work(exclusive=True)
    async def _load(self, commit: Commit) -> None:
        try:
            message, files, branches, current_branch = await asyncio.gather(
                self.git.commit_message(commit.sha),
                self.git.commit_files(commit),
                self.git.branches_containing(commit.sha),
                self.git.current_branch(),
            )
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git show")
            return
        if not self.query("#files-tree"):
            return  # children not mounted yet, or already unmounted at shutdown
        self._render_files(files)
        self._render_meta(commit, message, len(files), branches, current_branch)
        # rebuilding the tree may not move its cursor, so no highlight event
        # fires — refresh the cursor-gated keys explicitly
        self.screen.refresh_bindings()

    def _render_files(self, files: list[FileChange]) -> None:
        tree = self.query_one("#files-tree", Tree)
        tree.clear()
        self._add_nodes(tree.root, build_file_tree(files))
        tree.root.expand_all()

    def _add_nodes(self, node, group: dict) -> None:
        folders = sorted(k for k, v in group.items() if isinstance(v, dict))
        leaves = sorted(k for k, v in group.items() if not isinstance(v, dict))
        for name in folders:
            count = count_files(group[name])
            label = Text(f"{name}  ", style="bold")
            label.append(f"{count} file{'s' if count != 1 else ''}", style="dim")
            self._add_nodes(node.add(label, expand=False), group[name])
        for name in leaves:
            change: FileChange = group[name]
            label = Text(
                name,
                style=theme.status_style(
                    self.app.current_theme,
                    change.status,
                    STATUS_STYLES.get(change.status, ""),
                ),
            )
            if change.old_path:
                label.append(f"  ← {change.old_path}", style="dim")
            node.add_leaf(label, data=change)

    def _render_meta(
        self,
        commit: Commit,
        message: str,
        file_count: int,
        branches: list[str],
        current_branch: str,
    ) -> None:
        meta = Text()
        meta.append(f"{message}\n\n", style="bold")
        head_style = theme.status_style(self.app.current_theme, "?", theme.YELLOW)
        ref_style = theme.status_style(self.app.current_theme, "M", theme.BLUE)
        meta.append(f"{commit.short_sha} ", style=head_style)
        meta.append(f"{commit.author_name} ", style="bold")
        meta.append(f"<{commit.author_email}>\n", style=ref_style)
        meta.append(
            f"on {commit.authored_at.strftime('%d.%m.%Y at %H:%M')}\n",
            style="dim",
        )
        if commit.refs:
            meta.append("refs: ", style="dim")
            self._append_refs(meta, commit.refs, current_branch)
            meta.append("\n")
        if branches:
            meta.append(
                f"In {len(branches)} branch{'es' if len(branches) != 1 else ''}: ",
                style="dim",
            )
            shown = ", ".join(branches[:5])
            meta.append(shown, style=ref_style)
            if len(branches) > 5:
                meta.append(f" +{len(branches) - 5} more", style="dim")
            meta.append("\n")
        meta.append(
            f"{file_count} file{'s' if file_count != 1 else ''} changed",
            style="dim",
        )
        self.query_one("#commit-meta", Static).update(meta)

    def _append_refs(self, meta: Text, refs: tuple[str, ...], current_branch: str) -> None:
        detached = current_branch.endswith(" (detached)")
        skip_current = "HEAD" in refs and not detached and current_branch in refs
        head_style = theme.status_style(self.app.current_theme, "?", theme.YELLOW)
        ref_style = theme.status_style(self.app.current_theme, "M", theme.BLUE)
        first = True
        for ref in refs:
            if skip_current and ref == current_branch:
                continue
            if not first:
                meta.append(", ", style=ref_style)
            first = False
            if ref == "HEAD" and skip_current:
                meta.append(f"HEAD -> {current_branch}", style=f"bold {head_style}")
            elif ref == "HEAD":
                meta.append("HEAD", style=f"bold {head_style}")
            else:
                meta.append(ref, style=ref_style)
