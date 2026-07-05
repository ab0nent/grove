"""App footer: standard Textual Footer, but the quit key (and any tab-switch
key, should one ever be footer-shown again — the 1–6 numbers live in the tab
labels now) is pushed to the right edge, just before the command-palette key."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Footer, Static
from textual.widgets._footer import FooterKey


class GroveFooter(Footer):
    DEFAULT_CSS = """
    GroveFooter {
        layout: horizontal;
        dock: bottom;
        height: 1;
        scrollbar-size: 0 0;
        background: $background;
        color: $text-muted;
    }
    GroveFooter .footer-spacer {
        width: 1fr;
        height: 1;
    }
    GroveFooter FooterKey {
        background: $background;
        color: $text-muted;
    }
    GroveFooter FooterKey:hover {
        background: $panel;
    }
    GroveFooter FooterKey .footer-key--key {
        color: $primary;
        background: $background;
        text-style: bold;
        padding: 0 1;
    }
    GroveFooter FooterKey .footer-key--description {
        color: $text;
        background: $background;
        padding: 0 1 0 0;
    }
    GroveFooter FooterKey:hover .footer-key--key {
        color: $text;
        background: $primary;
    }
    GroveFooter FooterKey:hover .footer-key--description {
        color: $text;
        background: $panel;
    }
    GroveFooter FooterKey.-command-palette {
        border-left: vkey $primary;
        background: $background;
    }
    GroveFooter FooterKey.-command-palette .footer-key--key {
        color: $primary;
    }
    GroveFooter FooterKey.-command-palette:hover {
        background: $background;
    }
    GroveFooter FooterKey.-command-palette:hover .footer-key--key {
        color: $primary;
        background: $background;
    }
    GroveFooter FooterKey.-command-palette:hover .footer-key--description {
        color: $text;
        background: $background;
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
