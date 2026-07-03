"""Left pane: HEAD / Local / Remote / Tags tree with prefix grouping and filtering."""

from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Input, Tree

from grove.git.models import Ref
from grove.git.service import GitError, GitService


def group_by_prefix(refs: list[Ref]) -> dict:
    """Build a nested dict from slash-separated ref names: dict = folder, Ref = leaf."""
    root: dict = {}
    for ref in refs:
        parts = ref.name.split("/")
        node = root
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = node[part] = {}
            node = child
        node[parts[-1]] = ref
    return root


class BranchTreePanel(Vertical):
    BINDINGS = [
        ("c", "compare", "Compare with HEAD"),
        ("o", "checkout", "Checkout"),
        ("y", "copy_branch", "Copy name"),
    ]

    class BranchSelected(Message):
        def __init__(self, ref: str) -> None:
            self.ref = ref
            super().__init__()

    def __init__(self, git: GitService) -> None:
        super().__init__()
        self.git = git
        self._refs: list[Ref] = []

    def compose(self) -> ComposeResult:
        yield Input(placeholder="Filter branches…", id="branch-filter")
        tree: Tree = Tree("Refs", id="branch-tree")
        tree.show_root = False
        yield tree

    def on_mount(self) -> None:
        self.border_title = "Branches"
        self.load_refs()

    @work(exclusive=True)
    async def load_refs(self, keep_expanded: bool = False) -> None:
        try:
            self._refs = await self.git.refs()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git refs")
            return
        self._rebuild(self.query_one(Input).value, keep_expanded=keep_expanded)

    def _expanded_paths(self) -> set[tuple[str, ...]]:
        expanded: set[tuple[str, ...]] = set()

        def walk(node, path: tuple[str, ...]) -> None:
            for child in node.children:
                child_path = (*path, str(child.label))
                if child.allow_expand and child.is_expanded:
                    expanded.add(child_path)
                walk(child, child_path)

        walk(self.query_one(Tree).root, ())
        return expanded

    def _restore_expanded(self, expanded: set[tuple[str, ...]]) -> None:
        def walk(node, path: tuple[str, ...]) -> None:
            for child in node.children:
                child_path = (*path, str(child.label))
                if child.allow_expand:
                    if child_path in expanded:
                        child.expand()
                    else:
                        child.collapse()
                walk(child, child_path)

        walk(self.query_one(Tree).root, ())

    def _current_branch(self) -> str | None:
        return next((r.name for r in self._refs if r.kind == "local" and r.is_head), None)

    def _rebuild(self, needle: str, keep_expanded: bool = False) -> None:
        tree = self.query_one(Tree)
        expanded = self._expanded_paths() if keep_expanded else None
        tree.clear()
        needle = needle.strip().lower()
        current = self._current_branch()
        head_label = Text("HEAD → ")
        head_label.append(current or "detached", style="bold #56b6c2")
        tree.root.add_leaf(head_label, data="HEAD")
        sections = [("Local", "local"), ("Remote", "remote"), ("Tags", "tag")]
        for label, kind in sections:
            refs = [r for r in self._refs if r.kind == kind and needle in r.name.lower()]
            if not refs:
                continue
            section = tree.root.add(label, expand=bool(needle) or kind == "local")
            self._add_group(section, group_by_prefix(refs), expand=bool(needle))
        tree.root.expand()
        if expanded:
            self._restore_expanded(expanded)

    def _add_group(self, node, group: dict, *, expand: bool) -> None:
        folders = sorted(k for k, v in group.items() if isinstance(v, dict))
        leaves = sorted(k for k, v in group.items() if not isinstance(v, dict))
        for name in folders:
            child = node.add(name, expand=expand)
            self._add_group(child, group[name], expand=expand)
        for name in leaves:
            ref: Ref = group[name]
            label = Text(name)
            if ref.is_head:
                label.append(" ✦")
            if ref.ahead:
                label.append(f" ↑{ref.ahead}", style="#98c379")
            if ref.behind:
                label.append(f" ↓{ref.behind}", style="#e06c75")
            if ref.upstream_gone:
                label.append(" ⚠gone", style="dim #d19a66")
            node.add_leaf(label, data=ref.name)

    def on_input_changed(self, event: Input.Changed) -> None:
        self._rebuild(event.value)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.data:
            self.post_message(self.BranchSelected(event.node.data))

    def action_copy_branch(self) -> None:
        node = self.query_one(Tree).cursor_node
        if node is not None and node.data:
            self.app.copy_to_clipboard(node.data)
            self.notify(f"Copied {node.data}", timeout=2)

    def action_checkout(self) -> None:
        node = self.query_one(Tree).cursor_node
        name = node.data if node is not None else None
        ref = next((r for r in self._refs if r.name == name), None) if name != "HEAD" else None
        if ref is None:
            self.notify("Select a branch to check out", timeout=3)
            return
        if ref.kind != "local":
            self.notify("Checkout is only supported for local branches", timeout=3)
            return
        if ref.is_head:
            self.notify(f"Already on {ref.name}", timeout=2)
            return
        self._checkout(ref.name)

    @work(exclusive=True, group="checkout")
    async def _checkout(self, branch: str) -> None:
        try:
            await self.git.switch_branch(branch)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="checkout")
            return
        self.notify(f"Checked out {branch}", timeout=3)
        self.app.action_refresh()  # HEAD moved: reload branches, log, and local changes now

    def action_compare(self) -> None:
        from grove.widgets.compare_screen import CompareScreen

        node = self.query_one(Tree).cursor_node
        if node is None or not node.data:
            return
        if node.data == "HEAD":
            self.notify("Select a branch or tag to compare with HEAD", timeout=3)
            return
        self.app.push_screen(CompareScreen(self.git, target=node.data))
