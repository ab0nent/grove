"""Parsers for ``git log`` and ``--name-status`` output. Pure functions, no subprocess."""

from __future__ import annotations

from datetime import datetime

from grove.git.models import Commit, FileChange

FIELD_SEP = "\x01"
RECORD_SEP = "\x00"

# %aI (strict ISO author date) carries the author's UTC offset, so dates
# render in the zone the commit was made in (JetBrains-style), not the viewer's
LOG_FORMAT = FIELD_SEP.join(["%H", "%P", "%an", "%ae", "%aI", "%D", "%s"])


def parse_log(output: str) -> list[Commit]:
    commits: list[Commit] = []
    for record in output.split(RECORD_SEP):
        record = record.strip("\n")
        if not record:
            continue
        sha, parents, name, email, authored, refs, subject = record.split(FIELD_SEP, 6)
        commits.append(
            Commit(
                sha=sha,
                parents=tuple(parents.split()) if parents else (),
                author_name=name,
                author_email=email,
                authored_at=datetime.fromisoformat(authored),
                refs=_parse_decorations(refs),
                subject=subject,
            )
        )
    return commits


def _parse_decorations(refs: str) -> tuple[str, ...]:
    if not refs:
        return ()
    parts: list[str] = []
    for part in refs.split(", "):
        part = part.removeprefix("tag: ")
        if " -> " in part:  # "HEAD -> main"
            head, branch = part.split(" -> ", 1)
            parts.extend([head, branch])
        else:
            parts.append(part)
    return tuple(parts)


def parse_name_status(output: str, *, skip_sha: str | None = None) -> list[FileChange]:
    """Parse ``diff-tree -z --name-status`` output.

    Tokens are NUL-separated: STATUS, path — or STATUS, old_path, new_path for
    renames/copies. ``diff-tree --root`` prefixes output with the commit sha,
    which is skipped via *skip_sha*.
    """
    tokens = [t for t in output.split(RECORD_SEP) if t.strip("\n")]
    changes: list[FileChange] = []
    i = 0
    while i < len(tokens):
        token = tokens[i].strip("\n")
        if skip_sha and token == skip_sha:
            i += 1
            continue
        status = token[0]
        if status in ("R", "C"):
            changes.append(FileChange(status=status, path=tokens[i + 2], old_path=tokens[i + 1]))
            i += 3
        else:
            changes.append(FileChange(status=status, path=tokens[i + 1]))
            i += 2
    return changes
