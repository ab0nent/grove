"""Left pane: HEAD / Local / Remote / Tags tree with prefix grouping and filtering."""

from __future__ import annotations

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
    async def load_refs(self) -> None:
        try:
            self._refs = await self.git.refs()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git refs")
            return
        self._rebuild(self.query_one(Input).value)

    def _rebuild(self, needle: str) -> None:
        tree = self.query_one(Tree)
        tree.clear()
        needle = needle.strip().lower()
        tree.root.add_leaf("HEAD (Current Branch)", data="HEAD")
        sections = [("Local", "local"), ("Remote", "remote"), ("Tags", "tag")]
        for label, kind in sections:
            refs = [r for r in self._refs if r.kind == kind and needle in r.name.lower()]
            if not refs:
                continue
            section = tree.root.add(label, expand=bool(needle) or kind == "local")
            self._add_group(section, group_by_prefix(refs), expand=bool(needle))
        tree.root.expand()

    def _add_group(self, node, group: dict, *, expand: bool) -> None:
        folders = sorted(k for k, v in group.items() if isinstance(v, dict))
        leaves = sorted(k for k, v in group.items() if not isinstance(v, dict))
        for name in folders:
            child = node.add(name, expand=expand)
            self._add_group(child, group[name], expand=expand)
        for name in leaves:
            ref: Ref = group[name]
            label = f"{name} ✦" if ref.is_head else name
            node.add_leaf(label, data=ref.name)

    def on_input_changed(self, event: Input.Changed) -> None:
        self._rebuild(event.value)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.data:
            self.post_message(self.BranchSelected(event.node.data))
