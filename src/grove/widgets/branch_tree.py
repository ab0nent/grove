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
from textual.timer import Timer
from textual.widgets import Input, Tree

from grove.git.models import Ref
from grove.git.service import ConflictError, GitError, GitService
from grove.ui import theme

# seconds the cursor must rest on a ref before the graph previews its history —
# shorter than the typing debounces (0.4): arrow-key repeat is faster than typing
PREVIEW_DEBOUNCE = 0.3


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


class BranchTree(Tree):
    """The refs tree, remembering how the next selection event was produced —
    the WorkTree pattern (work_tree.py): Tree's messages don't say keyboard
    or mouse, and each click of a double click produces its own NodeSelected."""

    # 0 keyboard, 1 single click, 2+ double click
    _click_chain = 0

    def _on_click(self, event) -> None:
        # runs alongside Tree's own _on_click (every MRO handler is dispatched),
        # which does the actual selecting — this only remembers the chain
        self._click_chain = event.chain

    def consume_click(self) -> int:
        chain, self._click_chain = self._click_chain, 0
        return chain


class BranchTreePanel(Vertical):
    # enter is priority=True for the input-modal reason: Tree's own hidden
    # enter binding (select_cursor) would otherwise win the key and its footer
    # slot. Priority resolves App-down, so it would also fire from the filter
    # Input — check_action gates it to the tree.
    BINDINGS = [
        Binding("enter", "checkout", "Checkout", priority=True,
                tooltip="Check out the highlighted branch (git switch) — a remote "
                "branch gets a local branch tracking it, created if needed; "
                "double click does the same; just moving the cursor previews "
                "a ref's history without checking anything out"),
        Binding("d", "compare", "Compare with HEAD",
                tooltip="Compare the selected ref with the current branch"),
        Binding("n", "new_branch", "New branch",
                tooltip="Create a branch from the selected ref (or HEAD) and check it out"),
        Binding("m", "rename_branch", "Rename",
                tooltip="Rename the selected local branch"),
        Binding("x", "delete_branch", "Delete",
                tooltip="Delete the selected branch — a local branch locally, a "
                "remote branch on the remote itself (asks to confirm)"),
        Binding("r", "rebase", "Rebase onto",
                tooltip="Rebase the current branch's unpushed commits onto the selected branch"),
        Binding("M", "merge", "Merge", key_display="shift+m",
                tooltip="Merge the selected branch into the current branch"),
        Binding("u", "update", "Pull",
                tooltip="Pull the current branch from its upstream (always a merge, never a rebase)"),
        Binding("p", "push", "Push",
                tooltip="Push the current branch to its upstream — previews the outgoing "
                "commits first (plain push, never forced)"),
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
        self._preview_ref: str | None = None
        self._preview_timer: Timer | None = None

    def compose(self) -> ComposeResult:
        yield Input(
            placeholder="Filter branches…", id="branch-filter",
            tooltip="Filter branches and tags by name — esc clears",
        )
        tree: Tree = BranchTree("Refs", id="branch-tree")
        tree.show_root = False
        yield tree

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """The branch keys follow the selected node (JetBrains-style): rename
        offers itself for local branches only, delete for local non-current
        and remote branches (a remote one is deleted on the remote itself),
        checkout for any non-current branch (a remote one gets a local
        tracking branch), compare for any ref but the HEAD row, rebase/merge
        for other branches, pull/push only on a checked-out branch. The
        highlight handler and _rebuild call refresh_bindings() so the footer
        tracks the cursor."""
        try:
            tree = self.query_one(Tree)
            filter_input = self.query_one("#branch-filter", Input)
        except NoMatches:
            return None  # children not composed yet
        if self.screen.focused is filter_input:
            return None  # keys type into the filter input, not the tree
        if action == "checkout":
            # the priority enter binding fires even from the filter Input —
            # gate it to the tree so enter there stays the Input's own
            # (screen.focused, not has_focus — see on_tree_node_highlighted)
            if self.screen.focused is not tree:
                return None
            node = tree.cursor_node
            if node is not None and node.allow_expand:
                # gated off, the key falls through to Tree's own hidden enter,
                # which toggles the section or folder
                return None
            ref = self._selected_ref()
            return (ref is not None and ref.kind != "tag" and not ref.is_head) or None
        ref = self._selected_ref()
        if action == "compare":
            node = tree.cursor_node
            data = node.data if node is not None else None
            return (bool(data) and data != "HEAD") or None
        if action == "rename_branch":
            return (ref is not None and ref.kind == "local") or None
        if action == "delete_branch":
            return (
                ref is not None
                and (ref.kind == "remote" or (ref.kind == "local" and not ref.is_head))
            ) or None
        if action in ("rebase", "merge"):
            if self._current_branch() is None:
                return None  # detached HEAD: nothing to rebase or merge into
            return (ref is not None and ref.kind != "tag" and not ref.is_head) or None
        if action in ("update", "push"):
            return (self._current_branch() is not None) or None  # detached HEAD
        return True

    def on_mount(self) -> None:
        self.border_title = "Branches"
        self.app.theme_changed_signal.subscribe(self, self._on_theme_changed)
        self.load_refs()

    def _on_theme_changed(self, _) -> None:
        self._rebuild(self.query_one(Input).value, keep_expanded=True)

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
        current_theme = self.app.current_theme
        ref_style = theme.status_style(current_theme, "M", theme.BLUE)
        head_label = Text("HEAD  ", style="dim")
        head_label.append("→ ", style="dim")
        head_label.append(current or "detached", style=f"bold {ref_style}")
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
        # a rebuild can leave the cursor where no highlight event fires —
        # refresh the node-gated keys explicitly
        self.screen.refresh_bindings()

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
        current_theme = self.app.current_theme
        added_style = theme.status_style(current_theme, "A", theme.GREEN)
        untracked_style = theme.status_style(current_theme, "?", theme.YELLOW)
        conflict_style = theme.status_style(current_theme, "U", theme.RED)
        if ref.is_head:
            label = Text("✓ ", style=f"bold {added_style}")
            label.append(name, style="bold")
            label.append("  current", style="dim")
        elif ref.kind == "remote":
            label = Text(name, style="dim")
        elif ref.kind == "tag":
            label = Text("# ", style=untracked_style)
            label.append(name)
        else:
            label = Text(name)
        if ref.ahead:
            label.append(f"  ↑{ref.ahead}", style=added_style)
        if ref.behind:
            label.append(f"  ↓{ref.behind}", style=conflict_style)
        if ref.upstream_gone:
            label.append("  gone", style=untracked_style)
        return label

    def on_input_changed(self, event: Input.Changed) -> None:
        self._rebuild(event.value)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        # the graph follows the cursor: resting on a ref previews its history
        # (debounced — a log reload per arrow step would thrash), which frees
        # enter to mean checkout. Focus-gated so a rebuild resetting the
        # cursor never retargets the graph behind the user's back —
        # screen.focused, not has_focus: the latter is set by the queued
        # Focus event and still reads False for a highlight posted right
        # after focus() (Screen.set_focus assigns focused synchronously).
        # the branch keys are gated on the highlighted node (check_action),
        # and gates only re-evaluate on an explicit refresh
        self.screen.refresh_bindings()
        data = event.node.data
        if not data or data == self._preview_ref:
            return
        if self.screen.focused is not self.query_one(Tree):
            return
        if self._preview_timer is not None:
            self._preview_timer.stop()
        self._preview_ref = data
        self._preview_timer = self.set_timer(PREVIEW_DEBOUNCE, self._post_preview)

    def _post_preview(self) -> None:
        if self._preview_ref:
            self.post_message(self.BranchSelected(self._preview_ref))

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        # a single click only moves the cursor (the preview follows it); a
        # double click checks out, like enter
        if self.query_one(BranchTree).consume_click() >= 2:
            self.action_checkout()

    def action_checkout(self) -> None:
        tree = self.query_one(Tree)
        node = tree.cursor_node
        if node is not None and node.allow_expand:
            # the priority enter binding claims the key from Tree's own
            # select_cursor, so sections and folders must still toggle here
            node.toggle()
            return
        name = node.data if node is not None else None
        ref = next((r for r in self._refs if r.name == name), None) if name != "HEAD" else None
        if ref is None:
            self.notify("Select a branch to check out", timeout=3)
            return
        if ref.kind == "tag":
            self.notify("Checkout is not supported for tags", timeout=3)
            return
        if ref.is_head:
            self.notify(f"Already on {ref.name}", timeout=2)
            return
        if ref.kind == "remote":
            # JetBrains-style: checking out origin/foo means the local branch
            # foo — created tracking origin/foo when it doesn't exist yet
            # (git switch --guess), checked out as-is when it does
            local = ref.name.split("/", 1)[1]
            exists = any(r.kind == "local" and r.name == local for r in self._refs)
            self._checkout(local, from_remote=None if exists else ref.name)
            return
        self._checkout(ref.name)

    @work(exclusive=True, group="checkout")
    async def _checkout(self, branch: str, *, from_remote: str | None = None) -> None:
        try:
            await self.git.switch_branch(branch, guess=from_remote is not None)
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="checkout")
            return
        if from_remote is not None:
            self.notify(f"Created {branch} tracking {from_remote}", timeout=3)
        else:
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
        if ref is None or ref.kind == "tag":
            self.notify("Select a branch to delete", timeout=3)
            return
        if ref.kind == "remote":
            # JetBrains-style: deleting origin/topic means deleting topic on
            # origin itself (git push --delete) — outward-facing and not
            # undoable from here, hence its own strongly-worded confirmation
            self._confirm_remote_delete(ref.name)
            return
        if ref.is_head:
            self.notify("Cannot delete the checked-out branch", timeout=3)
            return
        # after the local delete, a still-existing tracked remote branch is
        # offered for deletion too (JetBrains' notification link, as a modal)
        upstream = ref.upstream if not ref.upstream_gone else None

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._delete(ref.name, upstream=upstream)

        self.app.push_screen(
            ConfirmModal(f"Delete branch {ref.name}?", title="Delete branch"), on_confirm
        )

    def _confirm_remote_delete(self, tracking_name: str, *, also: bool = False) -> None:
        """Confirm, then delete the branch behind remote-tracking ref
        *tracking_name* (e.g. ``origin/topic``) on its remote. *also* words
        the prompt as the follow-up after a local delete."""
        from grove.widgets.confirm_modal import ConfirmModal

        remote, _, branch = tracking_name.partition("/")
        lead = (
            f"Also delete the tracked remote branch {tracking_name}?"
            if also
            else f"Delete branch {tracking_name} on the remote?"
        )

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._delete_remote(remote, branch)

        self.app.push_screen(
            ConfirmModal(
                f"{lead}\n\n"
                f"Removes {branch} for everyone using {remote}; "
                "Grove cannot restore it.",
                title="Delete remote branch",
            ),
            on_confirm,
        )

    @work(group="branch-mutate")
    async def _delete_remote(self, remote: str, branch: str) -> None:
        try:
            await self.git.delete_remote_branch(remote, branch)
        except GitError as error:
            self.notify(
                error.stderr.strip() or str(error),
                severity="error",
                title="delete remote branch",
            )
            return
        self.notify(f"Deleted {branch} on {remote}", timeout=3)
        self.app.refresh_all()

    @work(group="branch-mutate")
    async def _delete(self, name: str, *, force: bool = False, upstream: str | None = None) -> None:
        """Delete via plain ``-d``; when git refuses an unmerged branch, offer
        force-delete behind a second confirmation instead of failing flat.
        After a successful delete, a tracked remote branch is offered for
        deletion too — behind its own confirmation, never automatically."""
        from grove.widgets.confirm_modal import ConfirmModal

        try:
            await self.git.delete_branch(name, force=force)
        except GitError as error:
            message = error.stderr.strip() or str(error)
            if not force and "not fully merged" in message:

                def on_confirm(confirmed: bool | None) -> None:
                    if confirmed:
                        self._delete(name, force=True, upstream=upstream)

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
        if upstream is not None:
            self._confirm_remote_delete(upstream, also=True)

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
                    resolvable=lambda: self.git.rebase_branch(ref.name, keep_conflicts=True),
                )

        self.app.push_screen(
            ConfirmModal(
                f"Rebase {current} onto {ref.name}?\n\n"
                f"Rewrites the unpushed commits of {current}. "
                "On conflict you can resolve in Grove or abort.",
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
                    resolvable=lambda: self.git.merge_branch(ref.name, keep_conflicts=True),
                )

        self.app.push_screen(
            ConfirmModal(
                f"Merge {ref.name} into {current}?\n\n"
                "On conflict you can resolve in Grove or abort.",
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
                "Fetches and merges; on conflict you can resolve in Grove or abort.",
                title="Pull",
            ),
            on_confirm,
        )

    @work(group="branch-mutate")
    async def _pull(self, branch: str) -> None:
        try:
            output = await self.git.pull()
        except ConflictError as error:
            self._report_conflict(error, lambda: self.git.pull(keep_conflicts=True))
            return
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title="pull")
            return
        up_to_date = "Already up to date" in output
        self.notify("Already up to date" if up_to_date else f"Pulled {branch}", timeout=3)
        self.app.refresh_all()

    def action_push(self) -> None:
        current = self._current_branch()
        if current is None:
            self.notify("Cannot push a detached HEAD", timeout=3)
            return
        self._begin_push(current)

    @work(group="branch-mutate")
    async def _begin_push(self, branch: str) -> None:
        """Resolve the upstream, then confirm the push. With an upstream, show
        the JetBrains-style Outgoing preview (the commits/files about to be
        pushed); on confirm run the unchanged ``_push``. Without one, show the
        same preview in *publish* mode — the commits this branch would introduce
        over the remote's default branch — and on confirm publish it with
        ``--set-upstream``; when the remote's default branch can't be resolved
        (no ``origin/HEAD``), fall back to the plain ConfirmModal → publish flow
        ``_push`` already owns."""
        from grove.widgets.confirm_modal import ConfirmModal
        from grove.widgets.outgoing_screen import OutgoingScreen

        try:
            upstream = await self.git.upstream_of_head()
        except GitError:
            upstream = None

        if upstream is None:
            base = await self.git.default_remote_branch()
            if base is not None:
                # publish preview: confirming it *is* the publish decision, so
                # go straight to the --set-upstream push (no second modal)
                def on_publish(result: str | None) -> None:
                    if result == "push":
                        self._push(branch, set_upstream=True)

                self.app.push_screen(
                    OutgoingScreen(
                        self.git, branch, f"origin/{branch}", base=base
                    ),
                    on_publish,
                )
                return

            def on_confirm(confirmed: bool | None) -> None:
                if confirmed:
                    self._push(branch)

            self.app.push_screen(
                ConfirmModal(
                    f"Push {branch} to its upstream?\n\n"
                    "A plain push: git refuses a non-fast-forward.",
                    title="Push",
                ),
                on_confirm,
            )
            return

        def on_outgoing(result: str | None) -> None:
            if result == "push":
                self._push(branch)
            elif result == "force":
                # the preview's shift+f — the double confirmation still gates
                # the actual force_push, exactly like the rejected-push path
                self._offer_force_push(branch, rejected=False)

        self.app.push_screen(OutgoingScreen(self.git, branch, upstream), on_outgoing)

    @work(group="branch-mutate")
    async def _push(self, branch: str, *, set_upstream: bool = False) -> None:
        """Plain push; when git refuses because the branch has no upstream,
        offer to publish it to origin behind a second confirmation. When git
        refuses because the branch has diverged (a non-fast-forward), offer a
        leased force-push behind a strongly-worded double confirmation — the
        only way force is ever reachable in Grove."""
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
            if not set_upstream and self._is_non_fast_forward(message):
                self._offer_force_push(branch)
                return
            self.notify(message, severity="error", title="push")
            return
        self.notify(f"Pushed {branch}", timeout=3)
        self.app.refresh_all()

    @staticmethod
    def _is_non_fast_forward(message: str) -> bool:
        """Whether a push's stderr says the branch diverged from its upstream —
        the signal that a plain push was rejected and a force-push could resolve
        it."""
        lowered = message.lower()
        return any(m in lowered for m in ("non-fast-forward", "fetch first", "[rejected]"))

    @work(group="branch-mutate")
    async def _offer_force_push(self, branch: str, *, rejected: bool = True) -> None:
        """Offer a leased force-push of *branch* behind two strongly-worded
        confirmations (the force-delete-unmerged-branch pattern) — never a bare
        ``--force``. Reached two ways: a plain push rejected as a
        non-fast-forward (``rejected=True``), or the Outgoing preview's Force
        push key (``rejected=False``). The wording adapts to whether the branch
        is actually behind: when it is, upstream commits would be discarded and
        both confirmations say so; when the branch is only ahead a force-push is
        a plain fast-forward that loses nothing, so the confirmations say that
        instead of crying wolf (git's lease still protects either way)."""
        from grove.widgets.confirm_modal import ConfirmModal

        try:
            upstream = await self.git.upstream_of_head()
        except GitError:
            upstream = None
        upstream_label = upstream or f"origin/{branch}"
        behind = 0
        try:
            div = await self.git.divergence("HEAD", "@{u}")
            behind = div[1] if div else 0
        except GitError:
            pass

        def on_second(confirmed: bool | None) -> None:
            if confirmed:
                self._do_force_push(branch)

        if behind:
            consequence = (
                f"Commits on {upstream_label} that are not in your local branch "
                "will be discarded for everyone."
            )
        else:
            consequence = (
                f"Your branch already contains everything on {upstream_label}, so "
                "nothing is discarded — this just force-updates the remote ref."
            )

        def on_first(confirmed: bool | None) -> None:
            if confirmed:
                self.app.push_screen(
                    ConfirmModal(
                        f"Really force-push {branch}?\n\n{consequence}",
                        title="Force push",
                    ),
                    on_second,
                )

        if rejected:
            situation = f"Push of {branch} was rejected — the upstream has moved on."
        elif behind:
            situation = (
                f"{branch} is {behind} commit{'s' if behind != 1 else ''} behind "
                f"{upstream_label} — a plain push would be rejected."
            )
        else:
            situation = (
                f"{branch} is ahead of {upstream_label}; a plain push (p) would work "
                "here without a force."
            )
        overwrite = (
            "This OVERWRITES the remote branch with your local history "
            "(safely leased, never a bare --force)."
            if behind
            else "This force-updates the remote branch (safely leased, never a bare "
            "--force)."
        )
        self.app.push_screen(
            ConfirmModal(
                f"{situation}\n\nForce push {branch}? {overwrite}",
                title="Force push",
            ),
            on_first,
        )

    @work(group="branch-mutate")
    async def _do_force_push(self, branch: str) -> None:
        """Run the leased force-push. A lease refusal means the remote moved
        since our last fetch, so the error notification points the user at the
        ``f`` fetch to re-inspect before trying again."""
        try:
            await self.git.force_push()
        except GitError as error:
            message = error.stderr.strip() or str(error)
            lowered = message.lower()
            if any(m in lowered for m in ("stale info", "rejected", "force-if-includes")):
                message += (
                    "\n\nThe remote moved since your last fetch. Fetch (f) and "
                    "re-inspect before force-pushing."
                )
            self.notify(message, severity="error", title="push")
            return
        self.notify(f"Force-pushed {branch}", timeout=3)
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
        resolvable: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        try:
            await action()
        except ConflictError as error:
            self._report_conflict(error, resolvable)
            return
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=title)
            return
        self.notify(done, timeout=3)
        if on_success is not None:
            on_success()
        self.app.refresh_all()  # refs (and possibly HEAD) changed: reload everything now

    def _report_conflict(
        self, error: ConflictError, resolvable: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        """Show the conflict report. The operation already aborted, so the repo
        is unchanged. When *resolvable* is given (merge/pull support in-app
        resolution), the modal offers Resolve; on confirm the op is re-run
        keeping its conflicts, via the app's shared resolve worker."""
        from grove.widgets.conflict_modal import ConflictReportModal

        def on_result(resolve: bool | None) -> None:
            if resolve and resolvable is not None:
                self.app.begin_conflict_resolve(error.operation, resolvable)

        self.app.push_screen(
            ConflictReportModal(error, resolvable=resolvable is not None), on_result
        )
