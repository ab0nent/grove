"""Translate Textual key names into the byte sequences a pty expects.

Pure layer — no Textual imports; the mapping only depends on Textual's key
*naming convention* (``"ctrl+c"``, ``"shift+tab"``, ``"f5"``, …).
"""

from __future__ import annotations

_SEQUENCES: dict[str, bytes] = {
    "enter": b"\r",
    "tab": b"\t",
    "backspace": b"\x7f",
    "escape": b"\x1b",
    "delete": b"\x1b[3~",
    "insert": b"\x1b[2~",
    "up": b"\x1b[A",
    "down": b"\x1b[B",
    "right": b"\x1b[C",
    "left": b"\x1b[D",
    "home": b"\x1b[H",
    "end": b"\x1b[F",
    "pageup": b"\x1b[5~",
    "pagedown": b"\x1b[6~",
    "shift+tab": b"\x1b[Z",
    "f1": b"\x1bOP",
    "f2": b"\x1bOQ",
    "f3": b"\x1bOR",
    "f4": b"\x1bOS",
    "f5": b"\x1b[15~",
    "f6": b"\x1b[17~",
    "f7": b"\x1b[18~",
    "f8": b"\x1b[19~",
    "f9": b"\x1b[20~",
    "f10": b"\x1b[21~",
    "f11": b"\x1b[23~",
    "f12": b"\x1b[24~",
    "ctrl+space": b"\x00",
    "ctrl+backslash": b"\x1c",  # SIGQUIT for the shell's foreground job
    "ctrl+right_square_bracket": b"\x1d",
    "ctrl+underscore": b"\x1f",
    "ctrl+up": b"\x1b[1;5A",
    "ctrl+down": b"\x1b[1;5B",
    "ctrl+right": b"\x1b[1;5C",
    "ctrl+left": b"\x1b[1;5D",
    "shift+up": b"\x1b[1;2A",
    "shift+down": b"\x1b[1;2B",
    "shift+right": b"\x1b[1;2C",
    "shift+left": b"\x1b[1;2D",
}


def encode_key(key: str, character: str | None) -> bytes | None:
    """Bytes to write to the pty for a key press, or None if untranslatable."""
    if key in _SEQUENCES:
        return _SEQUENCES[key]
    if key.startswith("ctrl+"):
        rest = key[5:]
        if len(rest) == 1 and "a" <= rest <= "z":
            return bytes([ord(rest) - 0x60])
        return None
    if key.startswith("alt+"):
        inner = encode_key(key[4:], None)
        if inner is None and len(key) == 5:
            inner = key[4:].encode()  # alt+<letter> → ESC-prefixed letter
        return b"\x1b" + inner if inner else None
    if character:
        return character.encode()
    return None
