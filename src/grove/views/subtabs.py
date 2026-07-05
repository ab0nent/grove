"""The subtab framework the Terminal and Explorer tabs share.

Both views put their content in an inner ``TabbedContent`` of
counter-numbered panes — shell sessions there, open files here — beside an
empty-state placeholder, exactly like the IDE's tool-window tabs. This
mixin holds the machinery that is identical between them: pane ids from a
counter that only goes up, the placeholder/tabs display toggle, stopping
the inner strip's ``TabActivated`` before it reaches ``GroveApp``'s
outer-tab handler, the mid-removal-safe active-pane lookup, and
focus-preserving pane removal. Removing a pane unmounts its content, so a
widget's unmount hook is its entire cleanup (the ``Terminal`` closes its
pty there; an editor pane has flushed its buffer before removal is asked
for).

A plain mixin, not a Widget: the two views extend different containers
(``Vertical`` / ``Horizontal``), and it deliberately declares no BINDINGS —
Textual's ``_merge_bindings`` collects those only from DOMNode subclasses
and would silently ignore a mixin's list (see the hunk-nav note in
CLAUDE.md), so keys stay on the concrete views.
"""

from __future__ import annotations

from typing import ClassVar

from textual import work
from textual.css.query import NoMatches
from textual.widgets import TabbedContent, TabPane


class SubTabbedView:
    """Mixin for a view whose content lives in counter-numbered subtabs.

    Subclasses set the three ClassVars, compose a ``TabbedContent`` with
    ``TABS_ID`` and a placeholder widget with ``PLACEHOLDER_ID``, and
    implement ``focus_pane``.
    """

    TABS_ID: ClassVar[str]
    PLACEHOLDER_ID: ClassVar[str]
    PANE_PREFIX: ClassVar[str]

    _pane_counter = 0  # pane numbers only ever go up, so ids never collide

    @property
    def _tabs(self) -> TabbedContent:
        return self.query_one(f"#{self.TABS_ID}", TabbedContent)

    def _next_pane_id(self) -> str:
        self._pane_counter += 1
        return f"{self.PANE_PREFIX}{self._pane_counter}"

    def on_mount(self) -> None:
        self._update_placeholder()

    def _update_placeholder(self) -> bool:
        """Show the placeholder or the tabs, whichever applies; returns
        whether any panes are open so overrides can toggle their own
        extras off the same answer."""
        has_panes = bool(self.query(f"#{self.TABS_ID} TabPane"))
        self.query_one(f"#{self.PLACEHOLDER_ID}").display = not has_panes
        self._tabs.display = has_panes
        return has_panes

    def _active_pane(self) -> TabPane | None:
        tabs = self._tabs
        if not tabs.active:
            return None
        try:
            return tabs.get_pane(tabs.active)
        except (ValueError, NoMatches):
            # mid-removal: the tab strip still names the pane but the pane
            # widget is already unmounted — and the footer's bindings
            # refresh calls check_action in exactly that window
            return None

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # inner subtab activations are this view's business — don't let them
        # bubble to GroveApp's outer-tab handler. Focus is deliberately left
        # alone: arrowing along the strip previews panes, and enter (or a
        # click into the content) moves into one.
        event.stop()

    @work
    async def _remove_panes(self, pane_ids: list[str]) -> None:
        tabs = self._tabs
        # only pull focus around if it was inside a removed pane — a removal
        # while the user works elsewhere (a background shell exit, the strip's
        # ✕ controls) must not steal focus
        focused = self.app.focused
        refocus = False
        for pane_id in pane_ids:
            try:
                pane = tabs.get_pane(pane_id)
            except (ValueError, NoMatches):
                continue  # already gone (racing removals)
            if focused is not None and (
                focused is pane or pane in focused.ancestors_with_self
            ):
                refocus = True
            await tabs.remove_pane(pane_id)
        self._update_placeholder()
        if refocus:
            self.focus_pane()

    def focus_pane(self) -> None:
        """Focus the active pane's content, or the view's resting place
        (placeholder, tree) when nothing is open."""
        raise NotImplementedError
