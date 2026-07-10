"""Shared diff rendering: syntax highlighting, intraline emphasis, unified & split layouts."""

from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from rich.syntax import Syntax
from rich.text import Span, Text
from textual.binding import Binding
from textual.widgets import RichLog

from grove.git.diff import DiffLine, FileDiff, Run, hunk_segments, intraline_spans
from grove.git.models import BlameLine
GUTTER_WIDTH = 12
ANNOTATION_STYLE = "#6a7380"
MAX_AUTHOR_WIDTH = 20
MIN_AUTHOR_WIDTH = 10

Spans = list[tuple[int, int]]


def without_background(style: Style | str) -> Style:
    if isinstance(style, str):
        style = Style.parse(style)
    return Style(
        color=style.color,
        bold=style.bold,
        dim=style.dim,
        italic=style.italic,
        underline=style.underline,
        blink=style.blink,
        blink2=style.blink2,
        reverse=style.reverse,
        conceal=style.conceal,
        strike=style.strike,
        underline2=style.underline2,
        frame=style.frame,
        encircle=style.encircle,
        overline=style.overline,
        link=style.link,
        meta=style.meta,
    )


@dataclass(frozen=True, slots=True)
class DiffPalette:
    add_fg: str
    del_fg: str
    add_bg: str
    del_bg: str
    add_emph: str
    del_emph: str
    hunk_style: str
    syntax_theme: str


DARK_DIFF = DiffPalette(
    add_fg="#7fb685",
    del_fg="#f87171",
    add_bg="on #102317",
    del_bg="on #2b1719",
    add_emph="on #1f3d27",
    del_emph="on #4a2024",
    hunk_style="italic #67e8f9 on #10202a",
    syntax_theme="github-dark",
)

LIGHT_DIFF = DiffPalette(
    add_fg="#166534",
    del_fg="#991b1b",
    add_bg="on #ecfdf3",
    del_bg="on #fff1f2",
    add_emph="on #bbf7d0",
    del_emph="on #fecdd3",
    hunk_style="italic #0369a1 on #e0f2fe",
    syntax_theme="xcode",
)

SUPER_DARK_DIFF = DiffPalette(
    add_fg="#e5e5e5",
    del_fg="#a3a3a3",
    add_bg="on #171717",
    del_bg="on #0a0a0a",
    add_emph="on #262626",
    del_emph="on #171717",
    hunk_style="italic #fafafa on #171717",
    syntax_theme="",
)

MATERIAL_DIFF = DiffPalette(
    add_fg="#8ee9a7",
    del_fg="#ffb4ab",
    add_bg="on #123322",
    del_bg="on #3a1f24",
    add_emph="on #1f4a32",
    del_emph="on #573036",
    hunk_style="italic #80d8ff on #152a38",
    syntax_theme="material",
)


def blame_author_width(blame: dict[int, BlameLine] | None) -> int:
    """Author column width fitting the longest committed author, clamped."""
    author_lengths = [
        len(b.author) for b in (blame or {}).values() if not b.is_uncommitted
    ]
    return min(max([MIN_AUTHOR_WIDTH, *author_lengths]), MAX_AUTHOR_WIDTH)


def blame_annotation_width(author_width: int) -> int:
    """Total gutter width: "dd.mm.yy <author> <sha7> "."""
    return 8 + 1 + author_width + 1 + 7 + 1


def blame_cell(info: BlameLine | None, author_width: int) -> Text:
    """One JetBrains-style annotation cell, blank-padded when there is
    nothing to show — shared by the diff gutters and the Explorer editor's."""
    width = blame_annotation_width(author_width)
    if info is None:
        return Text(" " * width)
    if info.is_uncommitted:
        return Text(f"{'not committed yet':<{width - 1}} ", style="italic #d19a66")
    author = info.author[:author_width]
    cell = f"{info.authored_at:%d.%m.%y} {author:<{author_width}} {info.sha[:7]} "
    return Text(cell, style=ANNOTATION_STYLE)


HUNK_NAV_BINDINGS = [
    Binding("n", "next_hunk", "Next hunk",
            tooltip="Scroll the diff to the next hunk"),
    Binding("p", "prev_hunk", "Prev hunk",
            tooltip="Scroll the diff to the previous hunk"),
]


class HunkNavigation:
    """`n`/`p` next/previous-hunk keys, shared by every diff surface (the
    Local Changes panel and the modal diff screens).

    Hosts splice ``HUNK_NAV_BINDINGS`` into their own ``BINDINGS`` — Textual's
    ``_merge_bindings`` only collects ``BINDINGS`` from DOMNode subclasses, so
    a plain mixin's list would be silently ignored — and assign
    ``_hunk_offsets`` (the RichLog line index of each hunk header, from
    ``DiffRenderer.hunk_offsets``) on every render, an empty list for
    binary/empty diffs, then call ``refresh_bindings()``: the keys gate on
    there being a hunk to jump to.

    The *current* hunk (what ``n``/``p`` step from and what the Local Changes
    panel marks) is tracked explicitly in ``_active_hunk`` rather than derived
    purely from ``scroll_y``. Scroll alone can't address a trailing hunk whose
    header the viewport can never bring to the top — when the end of the file
    is already visible (or the whole diff fits on screen), the scroll clamps
    and every trailing hunk's offset stays ``> scroll_y`` forever, so a
    scroll-only "current hunk" would be stuck on the first hunk. Explicit
    tracking keeps every hunk reachable; ``_resolve_current_hunk`` still
    follows a manual scroll by falling back to the topmost on-screen hunk once
    the active hunk is scrolled out of view.
    """

    _hunk_offsets: list[int] = []
    _active_hunk: int = 0

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("next_hunk", "prev_hunk"):
            return bool(self._hunk_offsets) or None
        return True

    def action_next_hunk(self) -> None:
        self._go_to_hunk(self._resolve_current_hunk() + 1)

    def action_prev_hunk(self) -> None:
        self._go_to_hunk(self._resolve_current_hunk() - 1)

    def _go_to_hunk(self, index: int) -> None:
        """Make hunk *index* (clamped) the active one and scroll to bring its
        header into view. When the scroll clamps at the bottom the header
        simply stays where it is, but the active hunk still advances — that is
        what keeps trailing hunks reachable."""
        offsets = self._hunk_offsets
        if not offsets:
            return
        index = max(0, min(index, len(offsets) - 1))
        self._active_hunk = index
        self.query_one(RichLog).scroll_to(y=offsets[index], animate=False)
        self._on_active_hunk_changed()

    def _resolve_current_hunk(self) -> int:
        """The hunk the user means right now. Prefer the explicitly navigated
        ``_active_hunk`` while its header is on screen; if the user has scrolled
        it out of view, fall back to the topmost hunk at or above the viewport
        top (the classic scroll-derived notion). A trailing hunk pinned on
        screen by a bottom-clamped scroll counts as visible, so it stays
        reachable — the fix for marking only ever hitting the first hunk."""
        offsets = self._hunk_offsets
        if not offsets:
            return 0
        log = self.query_one(RichLog)
        y = round(log.scroll_y)
        height = log.scrollable_content_region.height
        active = self._active_hunk
        if 0 <= active < len(offsets) and y <= offsets[active] < y + height:
            return active
        index = 0
        for i, offset in enumerate(offsets):
            if offset <= y:
                index = i
            else:
                break
        return index

    def _on_active_hunk_changed(self) -> None:
        """Hook fired after ``n``/``p`` move the active hunk. Hosts that show a
        current-hunk indicator override it; the base is a no-op."""


class DiffRenderer:
    """Renders a parsed FileDiff into Rich Text lines, in unified or split layout.

    ``hunk_offsets`` holds the output line index of each hunk header after a
    render — the diff surfaces feed it to ``HunkNavigation``.

    When *blame* is given (new-file line number → BlameLine), every rendered row
    is prefixed with a JetBrains-style annotation gutter.
    """

    def __init__(
        self,
        path: str,
        blame: dict[int, BlameLine] | None = None,
        *,
        dark: bool = True,
        theme_name: str = "",
        marked: set[int] | None = None,
        mark_style: str = "",
        active: int | None = None,
    ) -> None:
        self.hunk_offsets: list[int] = []
        # hunk indices marked for a partial commit — rendered with a ● on the
        # hunk header, the Local Changes file-list convention
        self._marked = marked or set()
        self._mark_style = mark_style
        # the current hunk (the n/p cursor) — its header bar is emphasised so
        # the user can see what space will mark, even when the diff can't scroll
        self._active = active
        self._blame = blame
        self._author_width = blame_author_width(blame)
        self.annotation_width = blame_annotation_width(self._author_width)
        if theme_name == "Super Dark":
            self._palette = SUPER_DARK_DIFF
        elif theme_name == "Material":
            self._palette = MATERIAL_DIFF
        else:
            self._palette = DARK_DIFF if dark else LIGHT_DIFF
        self._syntax: Syntax | None = None
        if self._palette.syntax_theme:
            try:
                lexer = Syntax.guess_lexer(path, code="")
                if lexer and lexer not in ("default", "text"):
                    self._syntax = Syntax(
                        "",
                        lexer,
                        theme=self._palette.syntax_theme,
                        background_color="default",
                    )
            except Exception:
                self._syntax = None

    def render(self, diff: FileDiff, mode: str, width: int) -> list[Text]:
        if mode == "split":
            return self.split(diff, width)
        return self.unified(diff)

    # ----- unified ---------------------------------------------------------

    def _hunk_header(self, index: int, header: str) -> Text:
        """The hunk-header bar, prefixed with a ● when the hunk is marked for a
        partial commit. The base style carries the header background so the ●
        (in *mark_style*) sits on the same bar. The active (current) hunk's bar
        is emphasised (bold + reverse) so it reads as the n/p cursor."""
        base = self._palette.hunk_style
        if index == self._active:
            base = f"{base} bold reverse"
        text = Text(style=base)
        if index in self._marked:
            text.append("● ", style=self._mark_style)
        else:
            text.append("  ")
        text.append(header)
        return text

    def unified(self, diff: FileDiff) -> list[Text]:
        self.hunk_offsets = []
        out: list[Text] = []
        for index, hunk in enumerate(diff.hunks):
            self.hunk_offsets.append(len(out))
            out.append(self._hunk_header(index, hunk.header))
            for segment in hunk_segments(hunk):
                if isinstance(segment, Run):
                    emphasis = self._emphasis(segment)
                    for line in segment.dels:
                        out.append(self._unified_line(line, emphasis.get(id(line), [])))
                    for line in segment.adds:
                        out.append(self._unified_line(line, emphasis.get(id(line), [])))
                elif segment.kind == "meta":
                    out.append(Text(f"{'':{GUTTER_WIDTH}}{segment.text}", style="dim"))
                else:
                    out.append(self._unified_line(segment, []))
            out.append(Text())
        return out

    def _unified_line(self, line: DiffLine, spans: Spans) -> Text:
        old = f"{line.old:>5}" if line.old is not None else "     "
        new = f"{line.new:>5}" if line.new is not None else "     "
        rendered = self._annotation(line.new)
        rendered.append(f"{old} {new} ", style="dim")
        code = self._code(line.text)
        if line.kind == "add":
            rendered.append("+ ", style=f"{self._palette.add_fg} {self._palette.add_bg}")
            self._decorate(code, self._palette.add_bg, self._palette.add_emph, spans)
        elif line.kind == "del":
            rendered.append("- ", style=f"{self._palette.del_fg} {self._palette.del_bg}")
            self._decorate(code, self._palette.del_bg, self._palette.del_emph, spans)
        else:
            rendered.append("  ")
        rendered.append_text(code)
        return rendered

    # ----- side by side ----------------------------------------------------

    def split(self, diff: FileDiff, width: int) -> list[Text]:
        self.hunk_offsets = []
        annotation_width = self.annotation_width if self._blame is not None else 0
        column = max(24, (width - 3 - annotation_width) // 2)
        out: list[Text] = []
        for index, hunk in enumerate(diff.hunks):
            self.hunk_offsets.append(len(out))
            out.append(self._hunk_header(index, hunk.header))
            for segment in hunk_segments(hunk):
                if isinstance(segment, Run):
                    emphasis = self._emphasis(segment)
                    for i in range(max(len(segment.dels), len(segment.adds))):
                        left = segment.dels[i] if i < len(segment.dels) else None
                        right = segment.adds[i] if i < len(segment.adds) else None
                        out.append(self._split_row(left, right, emphasis, column))
                elif segment.kind == "meta":
                    out.append(Text(segment.text, style="dim"))
                else:
                    out.append(self._split_row(segment, segment, {}, column))
            out.append(Text())
        return out

    def _split_row(
        self,
        left: DiffLine | None,
        right: DiffLine | None,
        emphasis: dict[int, Spans],
        column: int,
    ) -> Text:
        row = self._annotation(right.new if right is not None else None)
        row.append_text(self._cell(left, "left", emphasis, column))
        row.append(" │ ", style="dim")
        row.append_text(self._cell(right, "right", emphasis, column))
        return row

    def _cell(
        self, line: DiffLine | None, side: str, emphasis: dict[int, Spans], column: int
    ) -> Text:
        if line is None:
            return Text(" " * column)
        number = line.old if side == "left" else line.new
        gutter = f"{number:>5} " if number is not None else "      "
        content_width = column - len(gutter)
        code = self._code(line.text)
        background = ""
        if line.kind == "del" and side == "left":
            background = self._palette.del_bg
            line_spans = emphasis.get(id(line), [])
            self._decorate(
                code,
                self._palette.del_bg,
                self._palette.del_emph,
                line_spans,
            )
        elif line.kind == "add" and side == "right":
            background = self._palette.add_bg
            line_spans = emphasis.get(id(line), [])
            self._decorate(
                code,
                self._palette.add_bg,
                self._palette.add_emph,
                line_spans,
            )
        code.truncate(content_width, overflow="ellipsis")
        if len(code.plain) < content_width:
            code.append(" " * (content_width - len(code.plain)), style=background)
        cell = Text(gutter, style="dim")
        cell.append_text(code)
        return cell

    # ----- helpers ---------------------------------------------------------

    def _annotation(self, new_line_number: int | None) -> Text:
        """Blame gutter cell for a row, blank-padded when there is nothing to show."""
        if self._blame is None:
            return Text()
        info = self._blame.get(new_line_number) if new_line_number is not None else None
        return blame_cell(info, self._author_width)

    def _emphasis(self, run: Run) -> dict[int, Spans]:
        """Intraline word-diff spans for index-paired del/add lines, keyed by id(line)."""
        result: dict[int, Spans] = {}
        for old_line, new_line in zip(run.dels, run.adds):
            spans = intraline_spans(old_line.text, new_line.text)
            if spans is None:
                continue
            result[id(old_line)] = spans[0]
            result[id(new_line)] = spans[1]
        return result

    def _code(self, text: str) -> Text:
        if self._syntax is None:
            return Text(text)
        try:
            highlighted = self._syntax.highlight(text)
        except Exception:
            return Text(text)
        if highlighted.plain.endswith("\n"):
            highlighted.right_crop(1)
        highlighted.style = without_background(highlighted.style)
        highlighted.spans = [
            Span(span.start, span.end, without_background(span.style))
            for span in highlighted.spans
        ]
        return highlighted

    @staticmethod
    def _decorate(code: Text, background: str, emphasis_style: str, spans: Spans) -> None:
        code.stylize(background)
        for start, end in spans:
            code.stylize(emphasis_style, start, end)
