"""DataTable variant whose Enter binding is advertised in the footer as "Open diff"."""

from __future__ import annotations

from textual.binding import Binding
from textual.widgets import DataTable


class FilesTable(DataTable):
    BINDINGS = [Binding("enter", "select_cursor", "Open diff")]
