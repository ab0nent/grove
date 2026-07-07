"""The `?` help overlay: every key that works right now, grouped by panel.

The bindings come from a snapshot of the underlying screen's `active_bindings`
taken *before* this modal is pushed (pushing it changes `app.screen`), so the
list respects the same `check_action` gates the footer does — a key that can't
currently act simply isn't shown. This is the one place the footer-hidden keys
(the 1–6 tab numbers and the theme cycle) are spelled out.
"""

from __future__ import annotations

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from grove.widgets.footer import GroveFooter

# Friendlier group titles than the raw widget class names; anything not listed
# is humanized from its CamelCase class name.
_GROUP_TITLES = {
    "GroveApp": "Global",
    "ChangesListPanel": "Local Changes",
    "DiffPanel": "Diff",
    "CommitPanel": "Commit",
    "CommitGraphPanel": "Log — commit graph",
    "BranchTreePanel": "Log — branches",
    "CommitDetailsPanel": "Log — commit details",
    "WorkTree": "Explorer — tree",
    "EditorPanel": "Explorer — editor",
    "ExplorerView": "Explorer",
    "TerminalView": "Terminal",
    "Terminal": "Terminal — shell",
    "StashView": "Stash",
    "AIView": "AI",
}


def _humanize(class_name: str) -> str:
    """Split a CamelCase class name into words for a fallback group title."""
    words: list[str] = []
    current = ""
    for char in class_name:
        if char.isupper() and current:
            words.append(current)
            current = char
        else:
            current += char
    if current:
        words.append(current)
    return " ".join(words)


class HelpScreen(ModalScreen[None]):
    """A scrollable, panel-grouped list of the currently-active key bindings."""

    BINDINGS = [
        Binding("escape", "dismiss", "Close", tooltip="Close this help overlay"),
        Binding("question_mark", "dismiss", "Close", key_display="?", show=False,
                tooltip="Close this help overlay"),
        Binding("q", "dismiss", "Close", show=False,
                tooltip="Close this help overlay"),
    ]

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
        background: $background 60%;
    }
    #help-modal {
        width: 84%;
        max-width: 110;
        height: 82%;
        border: round $primary;
        border-title-color: $text;
        background: $surface;
    }
    #help-body {
        height: 1fr;
        padding: 1 1;
        scrollbar-size-vertical: 1;
        background: $surface;
        color: $text;
    }
    #help-body Static {
        background: $surface;
        margin-bottom: 1;
    }
    """

    def __init__(self, bindings) -> None:
        """`bindings` is a snapshot of the underlying screen's `active_bindings`
        mapping (key → ActiveBinding), captured before this modal was pushed."""
        super().__init__()
        # group by owning namespace, keeping first-seen order, and drop the
        # disabled entries (a gate said the key can't currently act)
        groups: dict[str, list[tuple[str, str, str]]] = {}
        for active in bindings.values():
            if not active.enabled:
                continue
            binding = active.binding
            group = type(active.node).__name__
            key = binding.key_display or binding.key
            desc = binding.description or ""
            tooltip = binding.tooltip or ""
            groups.setdefault(group, []).append((key, desc, tooltip))
        # "Global" (the app-level keys) sorts last; everything else keeps the
        # order active_bindings surfaced it in (closest-to-focus first)
        order = list(groups)
        self.groups = {
            name: groups[name]
            for name in sorted(order, key=lambda n: (n == "GroveApp", order.index(n)))
        }

    def compose(self) -> ComposeResult:
        with Vertical(id="help-modal"):
            with VerticalScroll(id="help-body"):
                if not self.groups:
                    yield Static(Text("No keys are active right now.", style="dim"))
                for name, rows in self.groups.items():
                    yield Static(self._group_table(name, rows))
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#help-modal", Vertical).border_title = (
            "Keys — press ? or esc to close"
        )

    def _group_table(self, name: str, rows: list[tuple[str, str, str]]) -> Table:
        # Rich can't parse Textual's `$primary`-style variables, so resolve the
        # accent color from the live theme to a concrete hex for the table.
        accent = self.app.current_theme.primary
        table = Table.grid(padding=(0, 2))
        table.add_column(style=f"bold {accent}", no_wrap=True, justify="right")
        table.add_column(no_wrap=True)
        table.add_column(style="dim")
        title = _GROUP_TITLES.get(name, _humanize(name))
        table.add_row(Text(title, style=f"bold {accent}"), "", "")
        for key, desc, tooltip in rows:
            table.add_row(key, desc, tooltip)
        return table
