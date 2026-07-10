"""Grove — a JetBrains-style Git tool window for the terminal."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from importlib import metadata
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import DiscoveryHit, Hits
from textual.system_commands import SystemCommandsProvider
from textual.containers import Horizontal
from textual.content import Content
from textual.widgets import Static, TabbedContent, TabPane

from grove.ai import AIService
from grove.config import DEFAULT_THEME, GroveConfig
from grove.git.service import ConflictError, GitError, GitService
from grove.ui.theme import (
    GROVE_THEME_LABELS,
    GROVE_THEME_NAMES,
    GROVE_THEMES,
)
from grove.views.ai_view import AIView
from grove.views.changes_view import ChangesView
from grove.views.explorer_view import ExplorerView
from grove.views.log_view import LogView
from grove.views.stash_view import StashView
from grove.views.terminal_view import TerminalView
from grove.widgets.footer import GroveFooter
from grove.widgets.terminal import Terminal


class GroveCommandsProvider(SystemCommandsProvider):
    """Grove's command-palette provider. Identical to Textual's, except the
    no-query discovery list preserves the order `get_system_commands` yields
    instead of re-sorting alphabetically — so `Cycle theme` sits under `Theme`
    and the `Go to:` tab switches stay in tab order at the bottom."""

    async def discover(self) -> Hits:
        for name, help_text, callback, discover in self.app.get_system_commands(
            self.screen
        ):
            if discover:
                yield DiscoveryHit(name, callback, help=help_text)


class GroveApp(App):
    TITLE = "Grove"
    POLL_INTERVAL = 3.0
    COMMANDS = {GroveCommandsProvider}

    CSS = """
    Screen {
        layers: base overlay;
        background: $background;
        color: $text;
    }
    TabbedContent {
        background: $background;
    }
    TabbedContent Tab {
        color: $text-muted;
        background: $background;
    }
    TabbedContent Tab:hover {
        color: $text;
        background: $panel;
    }
    TabbedContent Tab.-active {
        color: $text;
        text-style: bold;
        background: $surface;
    }
    TabPane {
        padding: 0;
        background: $background;
    }
    #corner-controls {
        layer: overlay;
        dock: right;
        width: auto;
        height: 1;
        background: $background;
    }
    #quit-corner {
        width: auto;
        height: 1;
        color: $text-muted;
        background: $background;
    }
    #quit-corner:hover {
        color: $text;
    }
    #repo-status {
        width: auto;
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $background;
    }
    BranchTreePanel {
        width: 24%;
        min-width: 24;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    #branch-filter, #log-search {
        border: none;
        height: 1;
        margin: 0 1;
        color: $text;
        background: $panel;
    }
    #branch-filter > .input--placeholder, #log-search > .input--placeholder {
        color: $text-muted;
    }
    #branch-filter > .input--cursor, #log-search > .input--cursor {
        background: $primary;
        color: $background;
    }
    #branch-filter > .input--selection, #log-search > .input--selection {
        background: $primary;
        color: $text;
    }
    #branch-filter:focus, #log-search:focus {
        background: $panel;
    }
    CommitGraphPanel {
        width: 46%;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    CommitGraphPanel DataTable {
        height: 100%;
        scrollbar-size-vertical: 1;
        background: $surface;
        color: $text;
    }
    CommitGraphPanel DataTable > .datatable--header {
        background: $panel;
        color: $text-muted;
        text-style: bold;
    }
    CommitGraphPanel DataTable > .datatable--cursor {
        background: $primary;
        color: $text;
    }
    CommitGraphPanel DataTable > .datatable--hover {
        background: $panel;
    }
    CommitGraphPanel DataTable > .datatable--even-row {
        background: $panel 35%;
    }
    CommitDetailsPanel {
        width: 30%;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    #files-tree {
        height: 60%;
        background: $surface;
        border-bottom: solid $border;
    }
    #commit-meta-scroll {
        height: 1fr;  /* shrinks when the AI summary card opens below it */
        padding: 0 1;
        background: $surface;
    }
    Tree {
        scrollbar-size-vertical: 1;
        background: $surface;
        color: $text;
    }
    Tree > .tree--guides {
        color: $border;
    }
    Tree > .tree--guides-hover {
        color: $text-muted;
    }
    Tree > .tree--highlight-line {
        background: $panel;
    }
    Tree > .tree--cursor {
        background: $panel;
        color: $text;
        text-style: none;
    }
    Tree:focus {
        background: $surface;
    }
    Tree:focus > .tree--cursor {
        background: $primary;
        color: $text;
        text-style: bold;
    }
    ChangesListPanel {
        width: 32%;
        min-width: 28;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    ChangesListPanel DataTable {
        height: 1fr;
        scrollbar-size-vertical: 1;
        background: $surface;
        color: $text;
    }
    ChangesListPanel DataTable > .datatable--cursor {
        background: $primary;
        color: $text;
    }
    ChangesListPanel DataTable > .datatable--hover {
        background: $panel;
    }
    ChangesListPanel DataTable > .datatable--even-row {
        background: $panel 35%;
    }
    #changes-legend {
        height: auto;
        padding: 0 1;
        background: $surface;
        border-top: solid $border;
        border-title-color: $text-muted;
    }
    DiffPanel {
        width: 68%;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    DiffPanel RichLog {
        height: 100%;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
        background: $background;
        color: $text;
    }
    #stash-list {
        width: 55%;
        height: 100%;
        scrollbar-size-vertical: 1;
        background: $surface;
    }
    #stash-files-side {
        width: 45%;
        background: $surface;
        border-left: solid $border;
    }
    #stash-files-header {
        height: 1;
        padding: 0 1;
        color: $text-muted;
        background: $panel;
    }
    #stash-files {
        height: 1fr;
        scrollbar-size-vertical: 1;
        background: $surface;
    }
    #ai-form {
        width: 72;
        max-width: 100%;
        height: auto;
        margin: 1 2;
        padding: 1 2;
        background: $surface;
        border: solid $border;
        border-title-color: $text;
    }
    #ai-help {
        color: $text-muted;
    }
    #ai-docs {
        color: $text-muted;
        margin-top: 1;
        margin-bottom: 1;
        link-color: $primary;
    }
    #ai-form .ai-label {
        margin-top: 1;
        color: $text-muted;
    }
    #ai-form Input {
        color: $text;
        background: $panel;
    }
    #ai-address-row {
        height: auto;
        align-vertical: middle;
    }
    #ai-address-row Input {
        width: 1fr;
    }
    #ai-apply {
        margin-left: 1;
        min-width: 9;
    }
    #ai-apply:focus {
        /* the default is `bold reverse`, which reads as the button turning white
           and staying that way after a click — keep focus visible via bold only */
        text-style: bold;
    }
    #ai-status {
        margin-top: 1;
    }
    #term-placeholder {
        width: 1fr;
        height: 1fr;
        content-align: center middle;
        color: $text-muted;
        background: $background;
    }
    #explorer-panel {
        width: 32%;
        min-width: 28;
        height: 1fr;
        background: $surface;
        border: solid $border;
    }
    #explorer-title {
        height: 1;
        padding: 0 1;
        background: $surface;
        color: $text;
        text-style: bold;
    }
    #explorer-tree {
        width: 100%;
        height: 1fr;
        background: $surface;
        border: none;
        border-title-color: $text;
        scrollbar-size: 0 0;
    }
    #editor-side {
        width: 68%;
        background: $background;
    }
    #editor-tab-controls {
        /* overlay: sits on the right end of the subtab strip row without
           taking layout space, like the app's ✕ quit corner */
        layer: overlay;
        dock: right;
        width: auto;
        height: 1;
        color: $text-muted;
        background: $background;
    }
    #editor-tab-controls:hover {
        color: $text;
    }
    #editor-tabs TabPane {
        padding: 0;
        background: $background;
    }
    EditorPanel {
        height: 1fr;
        background: $surface;
        border: round $border;
        border-title-color: $text;
        border-subtitle-color: $warning;
    }
    EditorPanel TextArea {
        width: 1fr;
        height: 1fr;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
        background: $background;
        color: $text;
    }
    EditorPanel .editor-preview {
        /* the rendered markdown pane: half the panel in split view, all of
           it in preview-only view */
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        background: $background;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
    }
    EditorPanel .editor-preview Markdown {
        background: $background;
    }
    #editor-placeholder {
        width: 1fr;
        height: 1fr;
        content-align: center middle;
        color: $text-muted;
        background: $background;
    }
    """

    BINDINGS = [
        # hidden from the footer: the numbers live in the tab labels themselves
        # ("1 Local Changes"), JetBrains tool-window style, so repeating all six
        # in the footer only ate width the panel keys need
        Binding("1", "show_tab('tab-local-changes')", "Changes", show=False,
                tooltip="Local Changes — review, commit, and manage uncommitted files"),
        Binding("2", "show_tab('tab-log')", "Log", show=False,
                tooltip="Log — commit graph, branches, and history actions"),
        Binding("3", "show_tab('tab-explorer')", "Explorer", show=False,
                tooltip="Explorer — browse the work tree and edit files"),
        Binding("4", "show_tab('tab-terminal')", "Terminal", show=False,
                tooltip="Terminal — shell sessions in tabs, started in the repository root"),
        Binding("5", "show_tab('tab-stash')", "Stash", show=False,
                tooltip="Stash — stashed changesets"),
        Binding("6", "show_tab('tab-ai')", "AI", show=False,
                tooltip="AI — enable and configure the local Ollama assistant"),
        # hidden too: rarely used, and it stays reachable via the command palette
        Binding("ctrl+shift+l", "toggle_theme", "Theme", show=False,
                tooltip="Cycle Grove's built-in themes"),
        Binding("question_mark", "help", "Help", key_display="?",
                tooltip="Show every key that works right now, grouped by panel."),
        Binding("q", "confirm_quit", "Quit", tooltip="Quit Grove (asks to confirm)"),
        Binding("escape", "confirm_quit", "Quit", show=False),
        # shadow Textual's built-in priority ctrl+q (plain quit): quitting is
        # always confirmed in Grove
        Binding("ctrl+q", "confirm_quit", "Quit", show=False, priority=True,
                tooltip="Quit Grove (asks to confirm)"),
    ]

    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        for theme in GROVE_THEMES:
            self.register_theme(theme)
        self._keep_only_grove_themes()
        self.repo_path = repo_path
        self.git = GitService(repo_path)
        self.sub_title = str(repo_path)
        # project name shown left of the branch in the status strip — the repo
        # root folder's name (JetBrains-style). Seeded synchronously from the
        # launch path so it shows at once; on_mount refines it to the git
        # top-level so a subdirectory launch still names the project by its root
        self._project_name = Path(repo_path).resolve().name
        self._repo_state: str | None = None
        self._worktree_state: str | None = None
        # ambient status-badge state (tab labels + right-docked strip), refreshed
        # by the poll: current branch name and ahead/behind vs upstream
        self._branch: str | None = None
        self._divergence: tuple[int, int] | None = None
        # AI (Ollama) integration — opt-in, gated on a passing health check
        self.config = GroveConfig.load()
        self.theme = self._valid_theme(self.config.theme)
        self.ai = AIService(self.config)
        self.ai_available = False
        self.ai_health_detail = ""
        # model names the last health check saw on the server — feeds the AI
        # tab's model dropdown
        self.ai_models: list[str] = []

    def on_mount(self) -> None:
        self.set_interval(self.POLL_INTERVAL, self._poll)
        # periodic background fetch so ↓behind tracks the remote without a
        # manual fetch; 0 disables it (see GroveConfig.auto_fetch_interval)
        if self.config.auto_fetch_interval > 0:
            self.set_interval(self.config.auto_fetch_interval, self._auto_fetch)
        # land on the Log tab with the commit graph focused
        self.action_show_tab("tab-log")
        # show the status badges immediately — the first poll is 3s away
        self._refresh_badges()
        self._refresh_project_name()
        if self.config.ai_enabled:
            self.refresh_ai_health()

    @work(exclusive=True, group="project-name")
    async def _refresh_project_name(self) -> None:
        """Resolve the project name from the git top-level (once — it doesn't
        change) and refresh the strip. The synchronous __init__ seed already
        covers the common root launch; this corrects a subdirectory launch."""
        try:
            root = await self.git.repo_root()
        except GitError:
            return
        name = root.name
        if name and name != self._project_name:
            self._project_name = name
            self._update_status_strip()

    @work(exclusive=True, group="autofetch")
    async def _auto_fetch(self) -> None:
        """Background `git fetch --prune` on the configured interval. Runs the
        same sanctioned mutation as the manual `f` key but without a per-fetch
        confirmation (fetch only touches remote-tracking refs). The next poll
        notices the changed `refs/remotes` fingerprint and updates the ↓behind
        badge, so no explicit refresh is needed here. Errors (offline, auth) are
        swallowed — a background fetch that can't reach the remote is a no-op,
        not something to notify about every few minutes."""
        from grove.widgets.terminal import Terminal

        if isinstance(self.focused, Terminal):
            # the shell owns the screen and the user isn't asking for network
            # activity right now; the next tick after focus leaves catches up
            return
        try:
            await self.git.fetch_prune()
        except GitError:
            return

    @work(exclusive=True, group="poll")
    async def _poll(self) -> None:
        await self._poll_check()

    async def _poll_check(self) -> None:
        """Auto-refresh: reload only what a repo/worktree fingerprint says has changed."""
        if len(self.screen_stack) > 1:
            return  # don't reshuffle data underneath a modal
        from grove.widgets.terminal import Terminal

        if isinstance(self.focused, Terminal):
            # the user is typing into a shell and no git pane is on screen —
            # skip the fingerprint (a full worktree walk every tick); the
            # first tick after focus leaves the shell catches up
            return
        try:
            repo_state, worktree_state, dirty, stashes = await self.git.fingerprint_counts()
        except GitError:
            return
        first_poll = self._repo_state is None
        repo_changed = not first_poll and repo_state != self._repo_state
        worktree_changed = not first_poll and worktree_state != self._worktree_state
        self._repo_state = repo_state
        self._worktree_state = worktree_state

        from textual.css.query import NoMatches

        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        # teardown can prune the panes between the await above and these
        # queries, so a missing pane here is expected, not an error
        try:
            if repo_changed:
                self.query_one(BranchTreePanel).load_refs(keep_expanded=True)
                self.query_one(CommitGraphPanel).reload()
            if repo_changed or worktree_changed:
                # repo changes too: the Changes panel title shows the current branch,
                # which must track an external checkout even when status is unchanged
                self.query_one(ChangesView).refresh_status()
            if worktree_changed:
                self.query_one(StashView).refresh_stashes()
                # files appearing/disappearing show up in the work tree too; the
                # reload preserves expansion, and clean editor buffers follow
                # files rewritten on disk (a rollback, a checkout)
                self.query_one(ExplorerView).refresh_tree()
        except NoMatches:
            return

        # status badges: the branch and ahead/behind only change with repo
        # state, so re-read that single cheap divergence only then (or on the
        # baseline poll); the dirty/stash counts come free with the fingerprint
        if first_poll or repo_changed:
            self._branch = await self.git.current_branch()
            self._divergence = await self.git.divergence()
        self._update_badges(dirty, stashes)

    @work(exclusive=True, group="badges")
    async def _refresh_badges(self) -> None:
        """Recompute every status badge from scratch — used on mount and after
        the whole-app reload (``refresh_all``), where the poll's cached counts
        aren't at hand. The poll itself updates badges inline."""
        try:
            _, _, dirty, stashes = await self.git.fingerprint_counts()
            self._branch = await self.git.current_branch()
            self._divergence = await self.git.divergence()
        except GitError:
            return
        if not self.is_mounted:
            return
        self._update_badges(dirty, stashes)

    def _update_badges(self, dirty: int, stashes: int) -> None:
        """Write the dirty-file count onto the Local Changes tab, the stash count
        onto the Stash tab (both omitted when zero), and refresh the branch strip."""
        from textual.css.query import NoMatches

        # The guard must cover get_tab too, not just query_one: teardown can
        # prune TabbedContent's ContentTabs child while TabbedContent itself
        # stays mounted, and get_tab -> get_child_by_type(ContentTabs) then
        # raises NoMatches from the badge worker (surfacing as WorkerFailed).
        try:
            tabs = self.query_one(TabbedContent)
            local = f"Local Changes ({dirty})" if dirty else "Local Changes"
            stash = f"Stash ({stashes})" if stashes else "Stash"
            tabs.get_tab("tab-local-changes").label = self._tab_title("1", local)
            tabs.get_tab("tab-stash").label = self._tab_title("5", stash)
        except NoMatches:
            return  # torn down mid-poll — TabbedContent or its ContentTabs is gone
        self._update_status_strip()

    def _update_status_strip(self) -> None:
        """Right-docked ambient strip: ``<project> <branch> ↑ahead ↓behind``
        (project name brighter than the muted branch, arrows only when non-zero),
        or ``<project> detached`` on a detached HEAD. Reads the cached
        project/branch/divergence the poll and mount refresh."""
        from textual.css.query import NoMatches

        try:
            strip = self.query_one("#repo-status", Static)
        except NoMatches:
            return

        def esc(value: str) -> str:
            # a folder or branch name could contain a '[' that Content.from_markup
            # would read as a tag; escape it (branch names can't, but the project
            # name is an arbitrary directory name)
            return value.replace("\\", "\\\\").replace("[", "\\[")

        # the project name leads, in the brighter $text so it reads as the label
        lead = [f"[$text]{esc(self._project_name)}[/]"] if self._project_name else []
        # the branch and ahead/behind hang off it, muted; arrows only when non-zero
        rest: list[str] = []
        branch = self._branch or ""
        if branch.endswith("(detached)"):
            rest.append("[$text-muted]detached[/]")
        else:
            if branch:
                rest.append(f"[$text-muted]{esc(branch)}[/]")
            ahead, behind = self._divergence or (0, 0)
            if ahead:
                rest.append(f"[$success]↑{ahead}[/]")
            if behind:
                rest.append(f"[$warning]↓{behind}[/]")
        # a dim vertical bar separates the project label from the branch, but
        # only when both sides are present
        segments = lead + ["[$text-muted]│[/]"] + rest if lead and rest else lead + rest
        strip.update(Content.from_markup(" ".join(segments) + " "))

    @staticmethod
    def _tab_title(number: str, name: str) -> Content:
        # the number styled like a footer key ($primary bold, the same colors
        # GroveFooter gives .footer-key--key), so it reads as the tab's hotkey
        # rather than as part of the name
        return Content.from_markup(f"[bold $primary]{number}[/] {name}")

    def compose(self) -> ComposeResult:
        # tab labels carry their switch key (JetBrains tool-window numbers) —
        # the 1–6 bindings are footer-hidden, so this is where the keys show;
        # ordered by frequency of use: the two core git surfaces, then the
        # everyday workspaces, then occasional Stash, with the visit-once
        # AI settings form last
        with TabbedContent(initial="tab-log"):
            with TabPane(self._tab_title("1", "Local Changes"), id="tab-local-changes"):
                yield ChangesView(self.git)
            with TabPane(self._tab_title("2", "Log"), id="tab-log"):
                yield LogView(self.git)
            with TabPane(self._tab_title("3", "Explorer"), id="tab-explorer"):
                yield ExplorerView(self.repo_path, self.git)
            with TabPane(self._tab_title("4", "Terminal"), id="tab-terminal"):
                yield TerminalView(self.repo_path)
            with TabPane(self._tab_title("5", "Stash"), id="tab-stash"):
                yield StashView(self.git)
            with TabPane(self._tab_title("6", "AI"), id="tab-ai"):
                yield AIView()
        # overlay layer: sits on the empty right end of the tab bar row without
        # taking layout space; same link-action pattern as the modal ✕ close
        # controls. The two controls share one right-docked row so they lay out
        # side by side (status strip left, ✕ quit corner right) — docking each
        # to the right edge independently would overlap them on the overlay layer.
        quit_corner = Static("[@click=app.confirm_quit]✕ quit[/] ", id="quit-corner")
        quit_corner.tooltip = "Quit Grove (asks to confirm)"
        status_strip = Static("", id="repo-status")
        status_strip.tooltip = (
            "Current branch and how far it is ahead of (↑) or behind (↓) its "
            "upstream; updates every few seconds."
        )
        with Horizontal(id="corner-controls"):
            yield status_strip
            yield quit_corner
        yield GroveFooter()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Clicking a tab header leaves focus on the tab bar, so no panel keys would
        # be active until the user clicks into the pane — focus it on every
        # activation, however it was triggered (click, key, or programmatic).
        self._focus_pane(event.pane)
        if event.pane.id == "tab-local-changes":
            self.query_one(ChangesView).refresh_status()
        elif event.pane.id == "tab-stash":
            self.query_one(StashView).refresh_stashes()
        elif event.pane.id == "tab-ai":
            # re-check Ollama each time the tab is opened (no-op when disabled)
            self.refresh_ai_health()
        elif event.pane.id == "tab-terminal":
            # opening the tab with no sessions left starts a fresh shell
            self.query_one(TerminalView).ensure_session()
        elif event.pane.id == "tab-explorer":
            # catch up on files created or deleted since the tab was last open
            self.query_one(ExplorerView).refresh_tree()

    def action_confirm_quit(self) -> None:
        """Quit behind a yes/no modal — bound to q/escape and the ✕ corner control."""
        if len(self.screen_stack) > 1:
            return  # a modal is already up (possibly this one) — don't stack another
        from grove.widgets.confirm_modal import ConfirmModal

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self.exit()

        # the Explorer auto-saves; flushing here covers an edit made within
        # the last second, so quitting can never drop a buffer
        self.query_one(ExplorerView).flush_all()
        self.push_screen(ConfirmModal("Quit Grove?", title="Quit"), on_confirm)

    def _valid_theme(self, name: str) -> str:
        return name if name in GROVE_THEME_NAMES else DEFAULT_THEME

    def _keep_only_grove_themes(self) -> None:
        for theme_name in tuple(self.available_themes):
            if theme_name not in GROVE_THEME_NAMES:
                self.unregister_theme(theme_name)

    def action_toggle_theme(self) -> None:
        current = GROVE_THEME_NAMES.index(self._valid_theme(self.theme))
        next_theme = GROVE_THEME_NAMES[(current + 1) % len(GROVE_THEME_NAMES)]
        self.theme = next_theme
        label = GROVE_THEME_LABELS[next_theme]
        self.notify(f"{label} theme", timeout=2)

    def _watch_theme(self, theme_name: str) -> None:
        super()._watch_theme(theme_name)
        if (
            hasattr(self, "config")
            and theme_name in GROVE_THEME_NAMES
            and self.config.theme != theme_name
        ):
            self.config.theme = theme_name
            self.config.save()

    def action_toggle_staging_mode(self) -> None:
        """Flip the opt-in staging mode on the Local Changes tab, persist it, and
        rebuild the Changes pane in place. The config flag is otherwise
        startup-read only; this is the runtime switcher (command palette)."""
        enabled = not self.config.staging_mode
        self.config.staging_mode = enabled
        self.config.save()
        from textual.css.query import NoMatches

        try:
            self.query_one(ChangesView).set_staging_mode(enabled)
        except NoMatches:
            pass
        self.notify(
            f"Staging mode {'on' if enabled else 'off'}",
            title="Staging",
            timeout=2,
        )

    def action_show_tab(self, pane_id: str) -> None:
        tabs = self.query_one(TabbedContent)
        tabs.active = pane_id
        # Move focus into the new pane immediately: if the old pane's (now hidden)
        # widget kept focus, Textual's focus reset would flip the active tab back.
        # (The TabActivated handler focuses again later, which is a harmless no-op.)
        self._focus_pane(tabs.get_pane(pane_id))

    def get_system_commands(self, screen):
        """Grove's command-palette entries, in the order they should appear
        (GroveCommandsProvider preserves this order rather than sorting): Textual's
        defaults minus its unconfirmed Quit, with `Cycle theme` slotted under
        `Theme`; then Grove's staging/help entries; the `Go to:` tab switches in
        tab order; and the confirmed quit last."""
        from textual.app import SystemCommand

        for command in super().get_system_commands(screen):
            if command.callback == self.action_quit:
                continue  # replaced by the confirmed quit below
            yield command
            if command.title == "Theme":  # Grove's cycle sits right under it
                yield SystemCommand(
                    "Cycle theme",
                    "Cycle Grove's built-in themes",
                    self.action_toggle_theme,
                )
        yield SystemCommand(
            "Toggle staging mode",
            "Switch the Local Changes tab between classic marks and the "
            "Staged/Unstaged/Untracked index view (persists)",
            self.action_toggle_staging_mode,
        )
        yield SystemCommand(
            "Help", "Show every key that works right now, grouped by panel",
            self.action_help,
        )
        tabs = (
            ("tab-local-changes", "Local Changes"),
            ("tab-log", "Log"),
            ("tab-explorer", "Explorer"),
            ("tab-terminal", "Terminal"),
            ("tab-stash", "Stash"),
            ("tab-ai", "AI"),
        )
        for pane_id, name in tabs:
            yield SystemCommand(
                f"Go to: {name}",
                f"Switch to the {name} tab",
                lambda pane_id=pane_id: self.action_show_tab(pane_id),
            )
        yield SystemCommand(
            "Quit", "Quit Grove (asks to confirm)", self.action_confirm_quit
        )

    def action_help(self) -> None:
        """Open the `?` help overlay listing every currently-active key.
        No-ops while another screen is stacked (the same guard as
        action_confirm_quit), so pressing ? inside a modal does nothing."""
        if len(self.screen_stack) > 1:
            return
        from grove.widgets.help_screen import HelpScreen

        # snapshot the active bindings BEFORE pushing — pushing changes
        # app.screen, so we'd otherwise capture the help screen's own keys
        self.push_screen(HelpScreen(dict(self.screen.active_bindings)))

    def action_close_editor_tab(self, pane_id: str) -> None:
        """Close one Explorer editor subtab — the ✕ on the subtab's label.
        The label's link action lands here (app-qualified) because Textual's
        internal tab widget renders the label and takes no custom actions."""
        self.query_one(ExplorerView).close_pane(pane_id)

    def open_in_explorer(self, path: Path) -> None:
        """Switch to the Explorer tab with the given work-tree file open in an
        editor subtab — the `o` key on the Local Changes file list and the Log
        tab's commit-details file tree."""
        self.action_show_tab("tab-explorer")
        self.query_one(ExplorerView).open_path(path)

    def _focus_pane(self, pane: TabPane) -> None:
        from textual.css.query import NoMatches
        from textual.widgets import DataTable

        if pane.id == "tab-terminal":
            # drop straight into the active session's shell (or the placeholder)
            pane.query_one(TerminalView).focus_session()
            return
        if pane.id == "tab-explorer":
            # back into the open file's editor, or the tree when none is open
            pane.query_one(ExplorerView).focus_pane()
            return
        try:
            pane.query(DataTable).first().focus()
        except NoMatches:
            # panes without a DataTable (the AI tab) — focus the first form widget
            for widget in pane.query("Checkbox, Input"):
                widget.focus()
                break

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("show_tab", "confirm_quit", "toggle_theme", "help") and isinstance(
            self.focused, Terminal
        ):
            # with a shell focused these keys are typed into the shell, so the
            # footer must not advertise them (ctrl+o leaves the shell first)
            return None
        return True

    def refresh_all(self) -> None:
        """Reload every pane at once (used after branch checkout; the regular
        auto-refresh poll handles everything else)."""
        from grove.widgets.branch_tree import BranchTreePanel
        from grove.widgets.commit_graph import CommitGraphPanel

        self.query_one(BranchTreePanel).load_refs()
        graph = self.query_one(CommitGraphPanel)
        graph.set_ref(graph._ref)
        self.query_one(ChangesView).refresh_status()
        self.query_one(StashView).refresh_stashes()
        self._refresh_badges()

    @work(group="conflict-resolve")
    async def begin_conflict_resolve(
        self, operation: str, resolvable: Callable[[], Awaitable[None]]
    ) -> None:
        """Re-run a conflicting operation *keeping* its conflicts, then hand off
        to Local Changes for per-file resolution. *resolvable* runs the op with
        ``keep_conflicts=True``; the ``pending=True`` ``ConflictError`` it raises
        is the *expected, successful* outcome — the repo is now legitimately
        mid-operation. A non-pending failure (or an unexpected clean run) is
        surfaced/refreshed normally."""
        try:
            await resolvable()
        except ConflictError as error:
            if error.pending:
                self.action_show_tab("tab-local-changes")
                self.refresh_all()
                self.notify(
                    f"{operation.capitalize()} paused — resolve the conflicts, "
                    "then Continue or Abort in Local Changes.",
                    timeout=6,
                )
                return
            self.notify(error.stderr.strip() or str(error), severity="error", title=operation)
            return
        except GitError as error:
            self.notify(error.stderr.strip() or str(error), severity="error", title=operation)
            return
        # no conflict the second time (rare — the tree was restored by the abort)
        self.refresh_all()
        self.notify(f"{operation.capitalize()} completed with no conflicts", timeout=3)

    # ---- AI (Ollama) integration -------------------------------------------------

    def apply_ai_config(self, config: GroveConfig) -> None:
        """Persist a new AI config, rebuild the service, and re-run the health check.
        Called by the AI tab when the user toggles the checkbox or edits a field."""
        config = replace(config, theme=self._valid_theme(self.theme))
        self.config = config
        config.save()
        self.ai = AIService(config)
        self.ai_available = False
        self.ai_health_detail = ""
        self._render_ai_status()
        if config.ai_enabled:
            self.refresh_ai_health()

    @work(exclusive=True, group="ai-health")
    async def refresh_ai_health(self) -> None:
        if not self.config.ai_enabled:
            self.ai_available = False
            self.ai_health_detail = ""
            self.ai_models = []
            self._render_ai_status()
            return
        health = await self.ai.health_check()
        self.ai_available = health.reachable and health.model_present
        self.ai_health_detail = health.detail
        self.ai_models = health.models
        self._render_ai_status()

    def _render_ai_status(self) -> None:
        from textual.css.query import NoMatches

        try:
            self.query_one(AIView).render_status()
        except NoMatches:
            pass
        # AI availability gates the commit panel's draft button too
        from grove.widgets.commit_panel import CommitPanel

        for panel in self.query(CommitPanel):
            panel.refresh_ai_gate()
        # and the AI footer keys (generate/summarize/suggest): their
        # check_action gates re-evaluate on a bindings refresh
        self.screen.refresh_bindings()


def _version() -> str:
    try:
        return metadata.version("grove")
    except metadata.PackageNotFoundError:  # e.g. a PyInstaller binary without metadata
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="grove",
        description="A JetBrains-style Git tool window for the terminal.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="repository to open — any path inside it works (defaults to the current directory)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    args = parser.parse_args()
    path = Path(args.path).resolve() if args.path else Path.cwd()
    try:
        check = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        print("grove: git executable not found — install git and ensure it is on PATH",
              file=sys.stderr)
        raise SystemExit(1) from None
    if check.returncode != 0:
        print(f"grove: not a git repository: {path}", file=sys.stderr)
        raise SystemExit(1)
    GroveApp(Path(check.stdout.strip())).run()


if __name__ == "__main__":
    main()
