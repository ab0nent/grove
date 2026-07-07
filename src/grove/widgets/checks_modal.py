"""Pre-commit checks modal (Step 8).

Before Grove commits, it can run a list of user-configured *check* commands
(e.g. ``uv run pytest -q``, ``uv run ruff check``). These are the **user's own
shell commands**, configured by hand in the per-repo state JSON
(``commit_checks``) and run exactly like the Terminal tab's shell — via
``asyncio.create_subprocess_shell`` in the repo root — **never through
``GitService``**. This modal mutates nothing itself; it only reports each
check's pass/fail and gates the commit.

All checks pass → the modal dismisses ``True`` automatically and the normal
commit path continues. Any check fails → the modal stays open showing the
failing command's captured output and offers an explicit escape hatch:
``Commit anyway`` (dismiss ``True``) or ``Cancel`` (dismiss ``False``).
Cancelling while a check is still running kills its process group.
"""

from __future__ import annotations

import asyncio
import os
import signal
from contextlib import suppress
from pathlib import Path

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, RichLog

from grove.ui import theme
from grove.widgets.footer import GroveFooter


class ChecksModal(ModalScreen[bool]):
    """Runs the configured pre-commit checks and reports pass/fail.

    Dismisses ``True`` to let the commit proceed (all checks passed, or the user
    chose *Commit anyway*), ``False`` to cancel. Runs the user's own commands via
    a shell subprocess in the repo root — never through ``GitService``.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel",
                tooltip="Stop the checks and cancel the commit"),
        Binding("enter", "commit_anyway", "Commit anyway",
                tooltip="Commit despite the failed checks"),
    ]

    DEFAULT_CSS = """
    ChecksModal {
        align: center middle;
        background: $background 60%;
    }
    #checks-modal {
        width: 88;
        height: 24;
        border: round $primary;
        border-title-color: $text;
        background: $surface;
        padding: 0 1 1 1;
    }
    #checks-log {
        height: 1fr;
        margin: 1 0;
        background: $surface;
        border: none;
    }
    #checks-buttons {
        height: auto;
        align-horizontal: right;
    }
    #checks-buttons Button {
        margin-left: 1;
        min-width: 0; /* Button's default min-width: 16 pads compact labels */
    }
    """

    def __init__(self, checks: list[str], cwd: Path) -> None:
        super().__init__()
        self.checks = list(checks)
        self.cwd = cwd
        self._proc: asyncio.subprocess.Process | None = None
        self._failed = False

    def compose(self) -> ComposeResult:
        with Vertical(id="checks-modal"):
            yield RichLog(id="checks-log", markup=False, wrap=True, highlight=False)
            with Horizontal(id="checks-buttons"):
                yield Button(
                    "Commit anyway", id="checks-commit", compact=True,
                    tooltip="Commit despite the failed checks (enter)",
                )
                yield Button(
                    "Cancel", id="checks-cancel", compact=True,
                    tooltip="Cancel the commit and close (escape)",
                )
            yield GroveFooter()

    def on_mount(self) -> None:
        self.query_one("#checks-modal", Vertical).border_title = "Pre-commit checks"
        # buttons are the failure escape hatch — hidden until a check fails
        self.query_one("#checks-buttons", Horizontal).display = False
        self._run_checks()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "commit_anyway" and not self._failed:
            return None  # no override offered until a check has actually failed
        return True

    @work(exclusive=True, group="commit-checks")
    async def _run_checks(self) -> None:
        log = self.query_one("#checks-log", RichLog)
        for cmd in self.checks:
            log.write(Text(f"$ {cmd}", style="bold"))
            try:
                proc = await asyncio.create_subprocess_shell(
                    cmd,
                    cwd=str(self.cwd),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    start_new_session=True,  # own process group, so cancel kills the tree
                )
            except OSError as error:
                log.write(Text(f"✗ could not run: {error}", style=theme.RED))
                self._show_failure()
                return
            self._proc = proc
            assert proc.stdout is not None
            output = await proc.stdout.read()  # drains the pipe, so wait() can't deadlock
            returncode = await proc.wait()
            self._proc = None
            if not self.is_mounted:
                return  # cancelled while the check ran
            if returncode == 0:
                log.write(Text(f"✓ {cmd}", style=theme.GREEN))
                continue
            text = output.decode(errors="replace").rstrip("\n")
            if text:
                log.write(Text(text, style="dim"))
            log.write(Text(f"✗ {cmd} — exit {returncode}", style=theme.RED))
            self._show_failure()
            return
        if self.is_mounted:
            self.dismiss(True)  # every check passed — continue into the commit

    def _show_failure(self) -> None:
        self._failed = True
        log = self.query_one("#checks-log", RichLog)
        log.write(Text("\nChecks failed. Commit anyway, or cancel?", style="bold"))
        self.query_one("#checks-buttons", Horizontal).display = True
        self.refresh_bindings()  # the "commit anyway" enter key now applies
        self.query_one("#checks-commit", Button).focus()

    def _kill(self) -> None:
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with suppress(ProcessLookupError, OSError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)

    def action_cancel(self) -> None:
        self._kill()
        self.dismiss(False)

    def action_commit_anyway(self) -> None:
        if self._failed:
            self.dismiss(True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "checks-commit":
            self.action_commit_anyway()
        else:
            self.action_cancel()
