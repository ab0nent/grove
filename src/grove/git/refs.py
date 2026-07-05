"""Parser for ``git for-each-ref`` output. Pure functions, no subprocess."""

from __future__ import annotations

import re

from grove.git.models import Ref

REFS_FORMAT = (
    "%(refname)%09%(refname:short)%09%(objectname)%09%(HEAD)"
    "%09%(upstream:track)%09%(upstream:short)%09%(symref)"
)

_KINDS = {
    "refs/heads/": "local",
    "refs/remotes/": "remote",
    "refs/tags/": "tag",
}

_AHEAD = re.compile(r"ahead (\d+)")
_BEHIND = re.compile(r"behind (\d+)")


def parse_refs(output: str) -> list[Ref]:
    refs: list[Ref] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        refname, short, sha, head, track, upstream, symref = (line.split("\t") + [""] * 7)[:7]
        kind = next((k for prefix, k in _KINDS.items() if refname.startswith(prefix)), None)
        if kind is None:
            continue
        if symref:
            # symbolic origin/HEAD is noise in a branch tree — matched via
            # %(symref), because its %(refname:short) is just "origin"
            continue
        ahead_match = _AHEAD.search(track)
        behind_match = _BEHIND.search(track)
        refs.append(
            Ref(
                name=short,
                kind=kind,
                sha=sha,
                is_head=head == "*",
                ahead=int(ahead_match.group(1)) if ahead_match else 0,
                behind=int(behind_match.group(1)) if behind_match else 0,
                upstream_gone=track.strip() == "[gone]",
                upstream=upstream or None,
            )
        )
    return refs
