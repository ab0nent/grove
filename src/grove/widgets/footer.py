"""App footer: standard Textual Footer, but the tab-switch keys are pushed to
the right edge, sitting just before the command-palette key."""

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
        widgets = list(super().compose())
        tab_keys = [
            widget
            for widget in widgets
            if isinstance(widget, FooterKey) and widget.action.startswith("show_tab")
        ]
        for widget in widgets:
            if widget not in tab_keys:
                yield widget
        if tab_keys:
            # 1fr spacer pushes the tab keys right; the palette key itself is
            # docked right by Footer's own CSS, so it stays at the very edge.
            yield Static(classes="footer-spacer")
            yield from tab_keys
