"""Pure terminal layer: pty shell sessions and key encoding — no Textual imports."""

from grove.term.keys import encode_key
from grove.term.session import TerminalSession

__all__ = ["TerminalSession", "encode_key"]
