"""File-type icons for the Explorer work tree.

Two glyph sets, both keyed by a file-type "kind" derived from the name:

- **emoji** (the default): renders in any terminal font. Every glyph here is a
  genuinely wide character with default emoji presentation (no variation
  selector needed), so alignment is stable across terminals.
- **Nerd Font**: devicon-style glyphs with per-type colors, like ``eza
  --icons`` or an IDE's project tree. Only renders when the terminal uses a
  Nerd Font-patched font (https://www.nerdfonts.com/) — opt in via the
  ``nerd_font_icons`` config flag. Codepoints are restricted to ranges present
  in both Nerd Fonts v2 and v3 (Devicons, Seti-UI, Font Awesome, Font Logos).

This is a pure lookup module — no Textual imports — so it can be unit-tested
headlessly. Icons include their trailing space, matching ``DirectoryTree``'s
``ICON_*`` conventions.
"""

from __future__ import annotations

from pathlib import PurePath

# name (lowercased) → kind, checked before the suffix so e.g. README.md gets
# the readme icon, not the markdown one
_KIND_BY_NAME = {
    ".gitignore": "git",
    ".gitattributes": "git",
    ".gitmodules": "git",
    "dockerfile": "docker",
    "makefile": "make",
}

_KIND_BY_SUFFIX = {
    ".py": "python",
    ".pyi": "python",
    ".md": "markdown",
    ".markdown": "markdown",
    ".json": "json",
    ".toml": "conf",
    ".ini": "conf",
    ".cfg": "conf",
    ".conf": "conf",
    ".yaml": "conf",
    ".yml": "conf",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".sql": "sql",
    ".java": "java",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".xml": "xml",
    ".svg": "image",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".bmp": "image",
    ".ico": "image",
    ".webp": "image",
    ".zip": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".tgz": "archive",
    ".bz2": "archive",
    ".xz": "archive",
    ".7z": "archive",
    ".pdf": "pdf",
    ".lock": "lock",
    ".txt": "text",
}

_EMOJI = {
    "python": "🐍 ",
    "markdown": "📝 ",
    "json": "📋 ",
    "conf": "🔧 ",
    "html": "🌐 ",
    "css": "🎨 ",
    "javascript": "📜 ",
    "typescript": "📜 ",
    "rust": "🦀 ",
    "go": "🐹 ",
    "sql": "📊 ",
    "java": "☕ ",
    "shell": "🐚 ",
    "xml": "🧩 ",
    "image": "📷 ",
    "archive": "📦 ",
    "pdf": "📕 ",
    "lock": "🔒 ",
    "text": "📄 ",
    "git": "🙈 ",
    "docker": "🐳 ",
    "make": "🔨 ",
    "readme": "📖 ",
}
_EMOJI_DEFAULT = "📄 "

# kind → (glyph, color); glyphs as escapes since they render as tofu without a
# Nerd Font, colors from the palette nvim-web-devicons popularized
_NERD = {
    "python": ("\ue73c ", "#ffbc03"),      # nf-dev-python
    "markdown": ("\ue73e ", "#519aba"),    # nf-dev-markdown
    "json": ("\ue60b ", "#cbcb41"),        # nf-seti-json
    "conf": ("\uf013 ", "#6d8086"),        # nf-fa-gear
    "html": ("\ue736 ", "#e44d26"),        # nf-dev-html5
    "css": ("\ue749 ", "#42a5f5"),         # nf-dev-css3
    "javascript": ("\ue74e ", "#cbcb41"),  # nf-dev-javascript
    "typescript": ("\ue628 ", "#519aba"),  # nf-seti-typescript
    "rust": ("\ue7a8 ", "#dea584"),        # nf-dev-rust
    "go": ("\ue627 ", "#519aba"),          # nf-seti-go
    "sql": ("\uf1c0 ", "#dad8d8"),         # nf-fa-database
    "java": ("\ue738 ", "#cc3e44"),        # nf-dev-java
    "shell": ("\uf120 ", "#89e051"),       # nf-fa-terminal
    "xml": ("\uf121 ", "#e37933"),         # nf-fa-code
    "image": ("\uf1c5 ", "#a074c4"),       # nf-fa-file_image_o
    "archive": ("\uf1c6 ", "#eca517"),     # nf-fa-file_archive_o
    "pdf": ("\uf1c1 ", "#b30b00"),         # nf-fa-file_pdf_o
    "lock": ("\uf023 ", "#8d8d8d"),        # nf-fa-lock
    "text": ("\uf15c ", None),             # nf-fa-file_text
    "git": ("\ue702 ", "#f14e32"),         # nf-dev-git
    "docker": ("\uf308 ", "#458ee6"),      # nf-linux-docker
    "make": ("\uf0ad ", "#6d8086"),        # nf-fa-wrench
    "readme": ("\uf05a ", "#42a5f5"),      # nf-fa-info_circle
}
_NERD_DEFAULT = ("\uf016 ", None)          # nf-fa-file_o

_EMOJI_FOLDERS = ("📁 ", "📂 ")            # DirectoryTree's own defaults
_NERD_FOLDERS = ("\uf07b ", "\uf07c ")     # nf-fa-folder / nf-fa-folder_open
_NERD_FOLDERS_EMPTY = ("\uf114 ", "\uf115 ")  # nf-fa-folder_o / nf-fa-folder_open_o


def folder_icons(*, nerd: bool, empty: bool = False) -> tuple[str, str]:
    """The (closed, open) folder icons for the chosen glyph set. An empty
    folder gets outline glyphs in Nerd Font mode; emoji has no empty-folder
    variant, so the tree marks emptiness with a dim label suffix instead
    (which it applies in both modes, for consistency)."""
    if nerd:
        return _NERD_FOLDERS_EMPTY if empty else _NERD_FOLDERS
    return _EMOJI_FOLDERS


def file_icon(name: str, *, nerd: bool) -> tuple[str, str | None]:
    """The (icon, color) for a file name; color is a Rich color string or
    None to inherit the theme (emoji carry their own colors, so always None)."""
    kind = _kind(name)
    if nerd:
        return _NERD.get(kind, _NERD_DEFAULT)
    return (_EMOJI.get(kind, _EMOJI_DEFAULT), None)


def _kind(name: str) -> str:
    lower = name.lower()
    if lower in _KIND_BY_NAME:
        return _KIND_BY_NAME[lower]
    if lower.startswith("readme"):
        return "readme"
    return _KIND_BY_SUFFIX.get(PurePath(lower).suffix, "")
