"""A live shell session on a pty, emulated with a pyte screen.

Pure layer — no Textual imports allowed, the same boundary as ``grove.git``
and ``grove.ai``. The session runs the user's own shell: whatever it does to
the repository is the user's command, not Grove's, so it sits entirely
outside the ``GitService`` read-only story (nothing here ever goes near git).
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import signal
import struct
import termios
import threading
import time
from pathlib import Path
from typing import Callable

import pyte

BRACKETED_PASTE = 2004 << 5  # pyte stores private modes shifted left by 5


class TerminalSession:
    """One shell process on a pty plus the pyte screen holding its display.

    A daemon reader thread pumps pty output onto the asyncio loop, so
    ``screen`` is only ever touched from the loop thread. ``on_update`` fires
    there after every chunk of output; ``on_exit`` fires once, after the shell
    has terminated and been reaped.
    """

    def __init__(
        self,
        cwd: Path,
        *,
        on_update: Callable[[], None],
        on_exit: Callable[[int], None],
        cols: int = 80,
        rows: int = 24,
        shell: str | None = None,
    ) -> None:
        self.shell = shell or os.environ.get("SHELL") or "/bin/sh"
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.on_update = on_update
        self.on_exit = on_exit
        self.exit_status: int | None = None
        self._loop = asyncio.get_running_loop()
        self._closed = False
        # pty.fork in a threaded process draws a DeprecationWarning on 3.13+;
        # the child execs immediately (the safe fork-then-exec pattern), which
        # is how every pty-based terminal widget works
        pid, fd = pty.fork()
        if pid == 0:  # child: become the shell (never returns)
            try:
                os.chdir(cwd)
                os.environ["TERM"] = "xterm-256color"
                os.execvp(self.shell, [self.shell])
            except OSError:
                pass
            os._exit(127)
        self.pid = pid
        self._fd = fd
        self._set_winsize(rows, cols)
        threading.Thread(target=self._read_loop, daemon=True).start()

    # ---- loop-thread API (called by the widget) --------------------------------

    def write(self, data: bytes) -> None:
        """Send raw bytes (keystrokes, pastes) to the shell."""
        if self._closed:
            return
        try:
            os.write(self._fd, data)
        except OSError:
            pass  # pty vanished under us; the reader thread reports the exit

    def paste(self, text: str) -> None:
        """Send pasted text, honouring bracketed-paste mode when the
        application running in the shell has turned it on."""
        data = text.encode()
        if BRACKETED_PASTE in self.screen.mode:
            data = b"\x1b[200~" + data + b"\x1b[201~"
        self.write(data)

    def resize(self, rows: int, cols: int) -> None:
        """Resize both the emulated screen and the pty (SIGWINCH included)."""
        if self._closed or rows < 1 or cols < 1:
            return
        if (rows, cols) == (self.screen.lines, self.screen.columns):
            return
        self.screen.resize(rows, cols)
        self._set_winsize(rows, cols)
        self.on_update()

    def close(self) -> None:
        """SIGHUP the shell's process group and close the pty. The reader
        thread then reaps the process, escalating to SIGKILL if it lingers."""
        if self._closed:
            return
        self._closed = True
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.close(self._fd)
        except OSError:
            pass

    @property
    def text(self) -> str:
        """The visible screen as plain text (for tests and debugging)."""
        return "\n".join(self.screen.display)

    # ---- internals --------------------------------------------------------------

    def _set_winsize(self, rows: int, cols: int) -> None:
        try:
            fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def _read_loop(self) -> None:  # runs on the reader thread
        while True:
            try:
                data = os.read(self._fd, 65536)
            except OSError:  # EOF shows up as EIO on some platforms
                break
            if not data:
                break
            self._call_soon(self._feed, data)
        status = self._reap()
        self._call_soon(self._exited, status)

    def _reap(self) -> int:  # runs on the reader thread
        for _ in range(50):  # give the shell 5s after pty EOF, then force-kill
            try:
                pid, status = os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                return 0
            if pid:
                return os.waitstatus_to_exitcode(status)
            time.sleep(0.1)
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            return os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1])
        except ChildProcessError:
            return 0

    def _call_soon(self, fn: Callable, *args: object) -> None:
        try:
            self._loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:
            pass  # the loop is gone (app shutting down)

    def _feed(self, data: bytes) -> None:  # back on the loop thread
        self.stream.feed(data)
        self.on_update()

    def _exited(self, status: int) -> None:  # back on the loop thread
        self.exit_status = status
        if not self._closed:
            self._closed = True
            try:
                os.close(self._fd)
            except OSError:
                pass
        self.on_exit(status)
