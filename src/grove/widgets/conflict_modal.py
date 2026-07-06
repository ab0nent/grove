"""Read-only report shown when a merge/rebase/pull/cherry-pick/revert conflicts.

Grove aborts the operation outright (it has no conflict-resolution UI), so the
repo is already clean by the time this modal appears. It exists purely to tell
the user *which files* clashed, *what* was attempted, and the exact terminal
commands to redo it by hand — the Terminal tab (4) is one key away. It mutates
nothing.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from grove.git.service import ConflictError
from grove.ui import theme
from grove.widgets.compare_screen import modal_close
from grove.widgets.footer import GroveFooter

# Human-readable name per ConflictError.operation key.
_TITLES = {
    "merge": "Merge",
    "pull": "Pull",
    "rebase": "Rebase",
    "cherry-pick": "Cherry-pick",
    "revert": "Revert",
}

# The "do it manually" recipe per operation. ``{target}`` is the branch/commit
# involved (blank for pull, which takes no argument); ``{files}`` is the
# space-joined conflicting paths. Comment lines start with ``#``.
_MANUAL = {
    "merge": ["git merge {target}", "# edit the files below to resolve the markers",
              "git add {files}", "git commit"],
    "pull": ["git pull", "# edit the files below to resolve the markers",
             "git add {files}", "git commit"],
    "rebase": ["git rebase {target}", "# edit the files below to resolve the markers",
               "git add {files}", "git rebase --continue"],
    "cherry-pick": ["git cherry-pick {target}", "# edit the files below to resolve the markers",
                    "git add {files}", "git cherry-pick --continue"],
    "revert": ["git revert {target}", "# edit the files below to resolve the markers",
               "git add {files}", "git revert --continue"],
}


class ConflictReportModal(ModalScreen[None]):
    """Reports the conflicting files and the manual recipe; closes on esc/enter.

    Mutates nothing — the conflicting operation was already aborted before this
    modal was pushed.
    """

    BINDINGS = [
        Binding("escape", "dismiss", "Close", tooltip="Close this report"),
        Binding("enter", "dismiss", "Close", tooltip="Close this report"),
        Binding("q", "dismiss", "Close", show=False),
    ]

    DEFAULT_CSS = """
    ConflictReportModal {
        align: center middle;
        background: $background 60%;
    }
    #conflict-modal {
        width: 76;
        height: auto;
        max-height: 80%;
        border: round $error;
        border-title-color: $text;
        background: $surface;
    }
    #conflict-modal .modal-close {
        dock: top;
        height: 1;
        width: 100%;
        text-align: right;
        padding: 0 1;
        color: $text-muted;
    }
    #conflict-body {
        height: auto;
        max-height: 1fr;
        padding: 0 2 1 2;
        scrollbar-size-vertical: 1;
    }
    """

    def __init__(self, error: ConflictError) -> None:
        super().__init__()
        self.error = error

    def compose(self) -> ComposeResult:
        with Vertical(id="conflict-modal"):
            yield modal_close()
            with VerticalScroll(id="conflict-body"):
                yield Static(self._body())
            yield GroveFooter()

    def on_mount(self) -> None:
        title = _TITLES.get(self.error.operation, self.error.operation.title())
        self.query_one("#conflict-modal", Vertical).border_title = (
            f"{title} conflicted — aborted"
        )

    def _body(self) -> Text:
        error = self.error
        title = _TITLES.get(error.operation, error.operation.title())
        text = Text()
        text.append(
            f"The {title.lower()} hit conflicts and was aborted — your working "
            "tree is unchanged.\n\n",
            style="bold",
        )
        text.append("Conflicting files:\n", style="bold")
        for path in error.paths:
            text.append(f"  • {path}\n", style=theme.RED)
        files = " ".join(error.paths) if error.paths else "<files>"
        target = error.target or ""
        text.append("\nTo do it manually:\n", style="bold")
        for line in _MANUAL.get(error.operation, []):
            rendered = line.format(target=target, files=files).replace("  ", " ").strip()
            style = "dim italic" if line.startswith("#") else theme.CYAN
            text.append(f"  {rendered}\n", style=style)
        text.append("\nOpen the Terminal tab (4) to run these.", style="dim")
        return text
