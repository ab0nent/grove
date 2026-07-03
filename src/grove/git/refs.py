"""Parser for ``git for-each-ref`` output. Pure functions, no subprocess."""

from __future__ import annotations

from grove.git.models import Ref

REFS_FORMAT = "%(refname)%09%(refname:short)%09%(objectname)%09%(HEAD)"

_KINDS = {
    "refs/heads/": "local",
    "refs/remotes/": "remote",
    "refs/tags/": "tag",
}


def parse_refs(output: str) -> list[Ref]:
    refs: list[Ref] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        refname, short, sha, head = (line.split("\t") + [""])[:4]
        kind = next((k for prefix, k in _KINDS.items() if refname.startswith(prefix)), None)
        if kind is None:
            continue
        if kind == "remote" and short.endswith("/HEAD"):
            continue  # symbolic origin/HEAD is noise in a branch tree
        refs.append(Ref(name=short, kind=kind, sha=sha, is_head=head == "*"))
    return refs
