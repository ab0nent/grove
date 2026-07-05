"""DataTable variant where 'd' opens the diff, consistent with Commit Details.

Enter still selects (DataTable default) but stays out of the footer. Mouse
behavior matches Commit Details too: a single click only moves the cursor,
a double click opens the diff.
"""

from __future__ import annotations

from textual import events
from textual.binding import Binding
from textual.coordinate import Coordinate
from textual.widgets import DataTable


class FilesTable(DataTable):
    BINDINGS = [
        Binding("d", "select_cursor", "Diff",
                tooltip="Open the selected file's diff in a modal"),
        Binding("enter", "select_cursor", "Diff", show=False),
    ]

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "select_cursor" and not self.row_count:
            return None  # empty table: nothing under the cursor to open
        return True

    async def _on_click(self, event: events.Click) -> None:
        # DataTable posts RowSelected when a click lands on the row already
        # under the cursor — with one file in the pane every click does that,
        # opening the diff instantly. Single click on a row: move the cursor
        # only. Anything else (double click, header) falls through to
        # DataTable._on_click, which Textual dispatches next in the MRO
        # unless prevent_default() is called here.
        meta = event.style.meta
        row = meta.get("row", -1)
        column = meta.get("column", -1)
        if event.chain == 2 or row < 0 or column < 0:
            return
        event.prevent_default()
        self._set_hover_cursor(True)
        if self.show_cursor and self.cursor_type != "none":
            self.cursor_coordinate = Coordinate(row, column)
