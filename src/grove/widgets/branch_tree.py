"""Left pane: HEAD / Local / Remote / Tags tree with prefix grouping and filtering."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.message import Message
from textual.widgets import Input, Tree

from grove.git.models import Ref
from grove.git.service import GitError, GitService
from grove.ui import theme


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
        Binding("c", "compare", "Compare with HEAD",
                tooltip="Compare the selected ref with the current branch"),
        Binding("o", "checkout", "Checkout",
                tooltip="Check out the selected local branch (git switch)"),
        Binding("n", "new_branch", "New branch",
                tooltip="Create a branch from the selected ref (or HEAD) and check it out"),
        Binding("m", "rename_branch", "Rename",
                tooltip="Rename the selected local branch"),
        Binding("d", "delete_branch", "Delete",
                tooltip="Delete the selected local branch (asks to confirm)"),
        Binding("r", "rebase", "Rebase onto",
                tooltip="Rebase the current branch's unpushed commits onto the selected branch"),
        Binding("g", "merge", "Merge",
                tooltip="Merge the selected branch into the current branch"),
        Binding("u", "update", "Pull",
                tooltip="Pull the current branch from its upstream (always a merge, never a rebase)"),
        Binding("p", "push", "Push",
                tooltip="Push the current branch to its upstream — plain push, never forced"),
        Binding("f", "fetch", "Fetch/prune",
                tooltip="Fetch from the remote and prune stale remote-tracking branches"),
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
        yield Input(
            placeholder="Filter branches…", id="branch-filter",
            tooltip="Filter branches and tags by name — esc clears",
        )
        tree: Tree = Tree("Refs", id="branch-tree")
        tree.show_root = False
        yield tree

    def on_mount(self) -> None:
        self.border_title = "Branches"
        self.load_refs()

    def on_key(self, event) -> None:
        # escape in the filter clears it and returns to the tree, rather than
        # bubbling up to the app's quit-confirmation binding
        filter_input = self.query_one("#branch-filter", Input)
        if event.key == "escape" and filter_input.has_focus:
            event.stop()
            if filter_input.value:
                filter_input.value = ""
            self.query_one(Tree).focus()

    @work(exclusive=True)
    async def load_refs(self, keep_expanded: bool = False) -> None:
        try:
            self._refs = await self.git.refs()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="git refs")
            return
        try:
            self._rebuild(self.query_one(Input).value, keep_expanded=keep_expanded)
        except NoMatches:
            return  # app teardown can prune children while git runs; any may be gone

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
        head_label = Text("HEAD  ", style="dim")
        head_label.append("→ ", style="dim")
        head_label.append(current or "detached", style=f"bold {theme.BLUE}")
        tree.root.add_leaf(head_label, data="HEAD")
        sections = [("Local", "local"), ("Remote", "remote"), ("Tags", "tag")]
        for label, kind in sections:
            refs = [r for r in self._refs if r.kind == kind and needle in r.name.lower()]
            if not refs:
                continue
            section = tree.root.add(
                self._section_label(label, len(refs)), expand=bool(needle) or kind == "local"
            )
            self._add_group(section, group_by_prefix(refs), expand=bool(needle))
        tree.root.expand()
        if expanded:
            self._restore_expanded(expanded)

    def _add_group(self, node, group: dict, *, expand: bool) -> None:
        folders = sorted(k for k, v in group.items() if isinstance(v, dict))
        leaves = sorted(k for k, v in group.items() if not isinstance(v, dict))
        for name in folders:
            child = node.add(self._folder_label(name), expand=expand)
            self._add_group(child, group[name], expand=expand)
        for name in leaves:
            ref: Ref = group[name]
            node.add_leaf(self._ref_label(name, ref), data=ref.name)

    def _section_label(self, label: str, count: int) -> Text:
        text = Text(label.upper(), style="bold dim")
        text.append(f"  {count}", style="dim")
        return text

    def _folder_label(self, name: str) -> Text:
        text = Text(name, style="dim")
        text.append("/", style="dim")
        return text

    def _ref_label(self, name: str, ref: Ref) -> Text:
        if ref.is_head:
            label = Text("✓ ", style=f"bold {theme.GREEN}")
            label.append(name, style="bold")
            label.append("  current", style="dim")
        elif ref.kind == "remote":
            label = Text(name, style="dim")
        elif ref.kind == "tag":
            label = Text("# ", style=theme.YELLOW)
            label.append(name)
        else:
            label = Text(name)
        if ref.ahead:
            label.append(f"  ↑{ref.ahead}", style=theme.GREEN)
        if ref.behind:
            label.append(f"  ↓{ref.behind}", style=theme.RED)
        if ref.upstream_gone:
            label.append("  gone", style=theme.YELLOW)
        return label

    def on_input_changed(self, event: Input.Changed) -> None:
        self._rebuild(event.value)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.data:
            self.post_message(self.BranchSelected(event.node.data))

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
        self.app.refresh_all()  # HEAD moved: reload branches, log, and local changes now

    def action_compare(self) -> None:
        from grove.widgets.compare_screen import CompareScreen

        node = self.query_one(Tree).cursor_node
        if node is None or not node.data:
            return
        if node.data == "HEAD":
            self.notify("Select a branch or tag to compare with HEAD", timeout=3)
            return
        self.app.push_screen(CompareScreen(self.git, target=node.data))

    # --- branch management: the sanctioned mutations reachable from this panel ---

    def _selected_ref(self) -> Ref | None:
        node = self.query_one(Tree).cursor_node
        name = node.data if node is not None else None
        if not name or name == "HEAD":
            return None
        return next((r for r in self._refs if r.name == name), None)

    def action_new_branch(self) -> None:
        from grove.widgets.branch_modal import BranchNameModal

        ref = self._selected_ref()
        start = ref.name if ref else None  # HEAD row, folder, or no selection → from HEAD

        def on_name(name: str | None) -> None:
            if name:
                self._mutate(
                    lambda: self.git.create_branch(name, start),
                    f"Created and checked out {name}",
                    "new branch",
                )

        self.app.push_screen(
            BranchNameModal(f"New branch from {start or 'HEAD'}:", title="New Branch"),
            on_name,
        )

    def action_rename_branch(self) -> None:
        from grove.widgets.branch_modal import BranchNameModal

        ref = self._selected_ref()
        if ref is None or ref.kind != "local":
            self.notify("Select a local branch to rename", timeout=3)
            return

        def on_name(name: str | None) -> None:
            if name and name != ref.name:
                self._mutate(
                    lambda: self.git.rename_branch(ref.name, name),
                    f"Renamed {ref.name} to {name}",
                    "rename branch",
                    # retarget the log: it may be filtered on the old name
                    on_success=lambda: self.post_message(self.BranchSelected(name)),
                )

        self.app.push_screen(
            BranchNameModal(
                f"Rename branch {ref.name} to:", initial=ref.name, title="Rename Branch"
            ),
            on_name,
        )

    def action_delete_branch(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        ref = self._selected_ref()
        if ref is None or ref.kind != "local":
            self.notify("Select a local branch to delete", timeout=3)
            return
        if ref.is_head:
            self.notify("Cannot delete the checked-out branch", timeout=3)
            return

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._delete(ref.name)

        self.app.push_screen(
            ConfirmModal(f"Delete branch {ref.name}?", title="Delete branch"), on_confirm
        )

    @work(group="branch-mutate")
    async def _delete(self, name: str, *, force: bool = False) -> None:
        """Delete via plain ``-d``; when git refuses an unmerged branch, offer
        force-delete behind a second confirmation instead of failing flat."""
        from grove.widgets.confirm_modal import ConfirmModal

        try:
            await self.git.delete_branch(name, force=force)
        except GitError as error:
            message = error.stderr.strip() or str(error)
            if not force and "not fully merged" in message:

                def on_confirm(confirmed: bool | None) -> None:
                    if confirmed:
                        self._delete(name, force=True)

                self.app.push_screen(
                    ConfirmModal(
                        f"{name} is not fully merged into HEAD.\n\n"
                        "Force-delete it anyway? Its commits stay reachable through "
                        "the reflog until it expires.",
                        title="Force delete",
                    ),
                    on_confirm,
                )
                return
            self.notify(message, severity="error", title="delete branch")
            return
        self.notify(f"Deleted branch {name}", timeout=3)
        self.app.refresh_all()

    def action_rebase(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        ref = self._selected_ref()
        if ref is None or ref.kind == "tag":
            self.notify("Select a branch to rebase the current branch onto", timeout=3)
            return
        if ref.kind == "local" and ref.is_head:
            self.notify(f"Already on {ref.name}", timeout=3)
            return
        current = self._current_branch()
        if current is None:
            self.notify("Cannot rebase a detached HEAD", timeout=3)
            return

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.rebase_branch(ref.name),
                    f"Rebased {current} onto {ref.name}",
                    "rebase",
                )

        self.app.push_screen(
            ConfirmModal(
                f"Rebase {current} onto {ref.name}?\n\n"
                f"Rewrites the unpushed commits of {current}; "
                "a conflicting rebase is aborted.",
                title="Rebase",
            ),
            on_confirm,
        )

    def action_merge(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        ref = self._selected_ref()
        if ref is None or ref.kind == "tag":
            self.notify("Select a branch to merge into the current branch", timeout=3)
            return
        if ref.kind == "local" and ref.is_head:
            self.notify(f"Already on {ref.name}", timeout=3)
            return
        current = self._current_branch()
        if current is None:
            self.notify("Cannot merge onto a detached HEAD", timeout=3)
            return

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    lambda: self.git.merge_branch(ref.name),
                    f"Merged {ref.name} into {current}",
                    "merge",
                )

        self.app.push_screen(
            ConfirmModal(
                f"Merge {ref.name} into {current}?\n\n"
                "A conflicting merge is aborted.",
                title="Merge",
            ),
            on_confirm,
        )

    def action_update(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        current = self._current_branch()
        if current is None:
            self.notify("Cannot pull on a detached HEAD", timeout=3)
            return

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._pull(current)

        self.app.push_screen(
            ConfirmModal(
                f"Pull {current} from its upstream?\n\n"
                "Fetches and merges; a conflicting merge is aborted.",
                title="Pull",
            ),
            on_confirm,
        )

    @work(group="branch-mutate")
    async def _pull(self, branch: str) -> None:
        try:
            output = await self.git.pull()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="pull")
            return
        up_to_date = "Already up to date" in output
        self.notify("Already up to date" if up_to_date else f"Pulled {branch}", timeout=3)
        self.app.refresh_all()

    def action_push(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        current = self._current_branch()
        if current is None:
            self.notify("Cannot push a detached HEAD", timeout=3)
            return

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._push(current)

        self.app.push_screen(
            ConfirmModal(
                f"Push {current} to its upstream?\n\n"
                "A plain push: git refuses a non-fast-forward.",
                title="Push",
            ),
            on_confirm,
        )

    @work(group="branch-mutate")
    async def _push(self, branch: str, *, set_upstream: bool = False) -> None:
        """Plain push; when git refuses because the branch has no upstream,
        offer to publish it to origin behind a second confirmation."""
        from grove.widgets.confirm_modal import ConfirmModal

        try:
            await self.git.push(set_upstream=set_upstream)
        except GitError as error:
            message = error.stderr.strip() or str(error)
            if not set_upstream and "no upstream branch" in message:

                def on_confirm(confirmed: bool | None) -> None:
                    if confirmed:
                        self._push(branch, set_upstream=True)

                self.app.push_screen(
                    ConfirmModal(
                        f"{branch} has no upstream branch.\n\n"
                        f"Publish it to origin as origin/{branch}?",
                        title="Publish branch",
                    ),
                    on_confirm,
                )
                return
            self.notify(message, severity="error", title="push")
            return
        self.notify(f"Pushed {branch}", timeout=3)
        self.app.refresh_all()

    def action_fetch(self) -> None:
        from grove.widgets.confirm_modal import ConfirmModal

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._mutate(
                    self.git.fetch_prune,
                    "Fetched and pruned",
                    "fetch",
                )

        self.app.push_screen(
            ConfirmModal(
                "Fetch from origin and prune deleted remote branches?\n\n"
                "Updates remote-tracking refs only — nothing local is touched.",
                title="Fetch",
            ),
            on_confirm,
        )

    @work(group="branch-mutate")
    async def _mutate(
        self,
        action: Callable[[], Awaitable[None]],
        done: str,
        title: str,
        on_success: Callable[[], None] | None = None,
    ) -> None:
        try:
            await action()
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=title)
            return
        self.notify(done, timeout=3)
        if on_success is not None:
            on_success()
        self.app.refresh_all()  # refs (and possibly HEAD) changed: reload everything now
