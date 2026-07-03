"""DataTable variant where 'd' opens the diff, consistent with Commit Details.

Enter still selects (DataTable default) but stays out of the footer.
"""

from __future__ import annotations

from textual.binding import Binding
from textual.widgets import DataTable


class FilesTable(DataTable):
    BINDINGS = [
        Binding("d", "select_cursor", "Open diff"),
        Binding("enter", "select_cursor", "Open diff", show=False),
    ]
