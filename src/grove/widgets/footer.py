"""App footer: standard Textual Footer, but the tab-switch keys and the quit
key are pushed to the right edge, sitting just before the command-palette key."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Footer, Static
from textual.widgets._footer import FooterKey


class GroveFooter(Footer):
    DEFAULT_CSS = """
    GroveFooter .footer-spacer {
        width: 1fr;
        height: 1;
    }
    """

    def compose(self) -> ComposeResult:
        # hover tooltips come from each Binding's own tooltip= (Footer passes
        # them through to the keys) — define them at the binding, not here.
        # Keys whose check_action gate said no (the AI keys while AI is off)
        # come back disabled (Footer marks them with the -disabled class, not
        # the disabled reactive); hide them outright instead of graying them.
        widgets = [
            widget
            for widget in super().compose()
            if not (isinstance(widget, FooterKey) and widget.has_class("-disabled"))
        ]
        right_keys = [
            widget
            for widget in widgets
            if isinstance(widget, FooterKey)
            and (widget.action.startswith("show_tab") or widget.action == "confirm_quit")
        ]
        for widget in widgets:
            if widget not in right_keys:
                yield widget
        if right_keys:
            # 1fr spacer pushes these keys right; the palette key itself is
            # docked right by Footer's own CSS, so it stays at the very edge.
            yield Static(classes="footer-spacer")
            yield from right_keys
