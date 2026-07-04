"""Shared diff rendering: syntax highlighting, intraline emphasis, unified & split layouts."""

from __future__ import annotations

from rich.syntax import Syntax
from rich.text import Text

from grove.git.diff import DiffLine, FileDiff, Run, hunk_segments, intraline_spans
from grove.git.models import BlameLine

ADD_FG = "#98c379"
DEL_FG = "#e06c75"
ADD_BG = "on #1e2f1c"
DEL_BG = "on #362020"
ADD_EMPH = "on #2e5231"
DEL_EMPH = "on #5c2b2e"
HUNK_STYLE = "italic #56b6c2 on #1c2430"
GUTTER_WIDTH = 12
ANNOTATION_STYLE = "#6a7380"
MAX_AUTHOR_WIDTH = 20
MIN_AUTHOR_WIDTH = 10

Spans = list[tuple[int, int]]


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


class DiffRenderer:
    """Renders a parsed FileDiff into Rich Text lines, in unified or split layout.

    When *blame* is given (new-file line number → BlameLine), every rendered row
    is prefixed with a JetBrains-style annotation gutter.
    """

    def __init__(self, path: str, blame: dict[int, BlameLine] | None = None) -> None:
        self._blame = blame
        self._author_width = blame_author_width(blame)
        self.annotation_width = blame_annotation_width(self._author_width)
        self._syntax: Syntax | None = None
        try:
            lexer = Syntax.guess_lexer(path, code="")
            if lexer and lexer not in ("default", "text"):
                self._syntax = Syntax("", lexer, background_color="default")
        except Exception:
            self._syntax = None

    def render(self, diff: FileDiff, mode: str, width: int) -> list[Text]:
        if mode == "split":
            return self.split(diff, width)
        return self.unified(diff)

    # ----- unified ---------------------------------------------------------

    def unified(self, diff: FileDiff) -> list[Text]:
        out: list[Text] = []
        for hunk in diff.hunks:
            out.append(Text(hunk.header, style=HUNK_STYLE))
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
            rendered.append("+ ", style=f"{ADD_FG} {ADD_BG}")
            self._decorate(code, ADD_BG, ADD_EMPH, spans)
        elif line.kind == "del":
            rendered.append("- ", style=f"{DEL_FG} {DEL_BG}")
            self._decorate(code, DEL_BG, DEL_EMPH, spans)
        else:
            rendered.append("  ")
        rendered.append_text(code)
        return rendered

    # ----- side by side ----------------------------------------------------

    def split(self, diff: FileDiff, width: int) -> list[Text]:
        annotation_width = self.annotation_width if self._blame is not None else 0
        column = max(24, (width - 3 - annotation_width) // 2)
        out: list[Text] = []
        for hunk in diff.hunks:
            out.append(Text(hunk.header, style=HUNK_STYLE))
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
            background = DEL_BG
            self._decorate(code, DEL_BG, DEL_EMPH, emphasis.get(id(line), []))
        elif line.kind == "add" and side == "right":
            background = ADD_BG
            self._decorate(code, ADD_BG, ADD_EMPH, emphasis.get(id(line), []))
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
        return highlighted

    @staticmethod
    def _decorate(code: Text, background: str, emphasis_style: str, spans: Spans) -> None:
        code.stylize(background)
        for start, end in spans:
            code.stylize(emphasis_style, start, end)
