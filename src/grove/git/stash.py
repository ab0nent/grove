"""Parser for ``git stash list`` output. Pure functions, no subprocess."""

from __future__ import annotations

from datetime import datetime

from grove.git.models import StashEntry

FIELD_SEP = "\x01"
STASH_FORMAT = FIELD_SEP.join(["%gd", "%H", "%at", "%gs"])


def parse_stash_list(output: str) -> list[StashEntry]:
    entries: list[StashEntry] = []
    for record in output.split("\x00"):
        record = record.strip("\n")
        if not record:
            continue
        ref, sha, timestamp, message = record.split(FIELD_SEP, 3)
        entries.append(
            StashEntry(
                ref=ref,
                sha=sha,
                authored_at=datetime.fromtimestamp(int(timestamp)),
                message=message,
            )
        )
    return entries
