"""Terminal tab: shell sessions in subtabs — open, rename, close.

Each session is a real pty running the user's shell in the repository root.
Whatever runs there is the user's own command, outside Grove's read-only
guarantee (which covers what Grove itself does to the repo): Grove never
types into a session, it only displays it, and none of it goes through
``GitService``. Changes made in a session show up in the other tabs through
the normal auto-refresh poll.

Key model: with the shell focused, keys belong to the shell (``ctrl+t`` new
session, ``ctrl+o`` out to the session tab strip are the only exceptions).
With the tab strip or the empty-state placeholder focused, the view's own
bindings work: ``n`` new, ``m`` rename, ``x`` close, ``enter`` back into the
shell — plus the app-level tab and quit keys as everywhere else. A session
whose shell exits (``exit``, ``ctrl+d``) closes its tab by itself; activating
the Terminal tab with no sessions left opens a fresh one.

The subtab plumbing (pane ids, placeholder, focus-preserving removal) is
the shared ``SubTabbedView`` framework, common with the Explorer tab.
"""

from __future__ import annotations

from pathlib import Path

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.widgets import Static, TabbedContent, TabPane, Tabs

from grove.views.subtabs import SubTabbedView
from grove.widgets.confirm_modal import ConfirmModal
from grove.widgets.terminal import SessionNameModal, Terminal


class TerminalView(SubTabbedView, Vertical):
    TABS_ID = "term-tabs"
    PLACEHOLDER_ID = "term-placeholder"
    PANE_PREFIX = "term-session-"

    BINDINGS = [
        Binding("n", "new_session", "New session",
                tooltip="Open a new shell session in another tab "
                "(ctrl+t inside the shell does the same)"),
        Binding("m", "rename_session", "Rename",
                tooltip="Rename the selected session tab"),
        Binding("x", "close_session", "Close",
                tooltip="Close the selected session and terminate its shell "
                "(asks to confirm)"),
        Binding("enter", "focus_session", "To shell",
                tooltip="Move focus from the session tab strip into the "
                "selected session's shell"),
    ]

    def __init__(self, repo_path: Path) -> None:
        super().__init__()
        self.repo_path = repo_path
        self._adding = 0  # sessions currently being mounted (guards double-spawn)

    def compose(self) -> ComposeResult:
        placeholder = Static(
            "No terminal sessions — press n to open one.", id="term-placeholder"
        )
        placeholder.can_focus = True  # keeps the view's key bindings reachable
        placeholder.tooltip = "The Terminal tab is empty — press n to open a shell session"
        yield placeholder
        yield TabbedContent(id="term-tabs")

    # ---- session lifecycle -------------------------------------------------------

    def ensure_session(self) -> None:
        """Open a first session when the tab is activated with none running."""
        if self._adding == 0 and not self.query(Terminal):
            self.add_session()

    def action_new_session(self) -> None:
        self.add_session()

    def add_session(self) -> None:
        self._adding += 1
        self._add_session()

    @work
    async def _add_session(self) -> None:
        try:
            pane_id = self._next_pane_id()
            terminal = Terminal(self.repo_path)
            pane = TabPane(f"Session {self._pane_counter}", terminal, id=pane_id)
            tabs = self._tabs
            await tabs.add_pane(pane)
            self._update_placeholder()
            tabs.active = pane.id
            terminal.focus()
        finally:
            self._adding -= 1

    def action_close_session(self) -> None:
        pane = self._active_pane()
        if pane is None:
            return
        label = self._pane_label(pane.id)

        def on_result(confirmed: bool | None) -> None:
            if confirmed:
                # removal unmounts the Terminal, which closes its pty
                self._remove_panes([pane.id])

        self.app.push_screen(
            ConfirmModal(
                f"Close {label}?\n\nIts shell — and any command still running "
                "in it — will be terminated.",
                title="Close session",
            ),
            on_result,
        )

    def action_rename_session(self) -> None:
        pane = self._active_pane()
        if pane is None:
            return
        pane_id = pane.id or ""

        def on_result(name: str | None) -> None:
            if name:
                try:
                    self._tabs.get_tab(pane_id).label = name
                except (ValueError, NoMatches):
                    pass  # the session closed while the modal was up

        self.app.push_screen(
            SessionNameModal(
                f"Rename {self._pane_label(pane_id)}.",
                initial=self._pane_label(pane_id),
            ),
            on_result,
        )

    # ---- focus and messages --------------------------------------------------------

    def focus_session(self) -> None:
        """Focus the active session's shell, or the placeholder when empty."""
        pane = self._active_pane()
        if pane is not None:
            try:
                pane.query_one(Terminal).focus()
                return
            except NoMatches:
                pass
        self.query_one("#term-placeholder", Static).focus()

    def focus_pane(self) -> None:
        self.focus_session()

    def action_focus_session(self) -> None:
        self.focus_session()

    def on_terminal_new_session_request(self, event: Terminal.NewSessionRequest) -> None:
        event.stop()
        self.add_session()

    def on_terminal_leave_request(self, event: Terminal.LeaveRequest) -> None:
        event.stop()
        try:
            self.query_one("#term-tabs Tabs", Tabs).focus()
        except NoMatches:
            pass

    def on_terminal_exited(self, event: Terminal.Exited) -> None:
        event.stop()
        pane = event.terminal.query_ancestor(TabPane)
        if pane is not None and pane.id:
            self._remove_panes([pane.id])

    # ---- helpers --------------------------------------------------------------------

    def _pane_label(self, pane_id: str) -> str:
        try:
            return str(self._tabs.get_tab(pane_id).label)
        except (ValueError, NoMatches):
            return "session"

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if isinstance(self.screen.focused, Terminal):
            return None  # keys go to the shell — hide the footer keys too
        if action in ("rename_session", "close_session", "focus_session"):
            return True if self._active_pane() is not None else None
        return True
