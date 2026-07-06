"""Partial-patch assembly for hunk-level commits. Pure functions, no subprocess.

Grove's hunk-level commit (``GitService.commit_hunks``) works by reassembling a
valid unified patch that contains a file's original headers plus only the
*selected* hunks, then applying it to a throwaway index seeded from HEAD. The
selected hunks are sliced **verbatim** from the raw ``git diff`` text — never
re-serialized from a parsed structure — so byte-exact details ``git apply``
depends on (trailing ``\\ No newline at end of file`` markers, exact
whitespace) survive untouched. Selected hunks keep their original ``@@`` line
numbers; because the base is HEAD and the unselected hunks are simply absent,
same-file hunks apply independently against the HEAD blob.
"""

from __future__ import annotations


def split_file_diff(diff_text: str) -> tuple[list[str], list[list[str]]]:
    """Split a single-file unified diff into ``(header_lines, hunks)``.

    *header_lines* are everything before the first ``@@`` hunk header (the
    ``diff --git`` / ``index`` / ``---`` / ``+++`` lines). Each entry in
    *hunks* is the list of raw lines of one hunk, its ``@@`` header first.
    Both preserve their original line endings (``keepends``), so the pieces
    can be concatenated back into a byte-exact patch.
    """
    header: list[str] = []
    hunks: list[list[str]] = []
    current: list[str] | None = None
    for line in diff_text.splitlines(keepends=True):
        if line.startswith("@@"):
            if current is not None:
                hunks.append(current)
            current = [line]
        elif current is None:
            header.append(line)
        else:
            current.append(line)
    if current is not None:
        hunks.append(current)
    return header, hunks


def hunk_patch(diff_text: str, path: str, hunk_indices: set[int]) -> str:
    """Reassemble a unified patch containing only *hunk_indices* of *diff_text*.

    *diff_text* is the raw ``git diff --no-color HEAD -- <path>`` output for a
    single file. The returned patch keeps that file's original headers and the
    selected hunks sliced verbatim from the raw text, so ``git apply --cached``
    accepts it against a HEAD-seeded index.

    Raises ``ValueError`` if *diff_text* is not a single-file diff with hunks,
    or if *hunk_indices* selects nothing in range — the caller (``commit_hunks``)
    turns those into a ``GitError`` so the failure surfaces like any other.
    """
    if diff_text.count("diff --git ") > 1:
        raise ValueError(f"expected a single-file diff for {path!r}, got several")
    header, hunks = split_file_diff(diff_text)
    if not header or not hunks:
        raise ValueError(f"no diff hunks to commit for {path!r}")
    selected = [hunks[i] for i in sorted(hunk_indices) if 0 <= i < len(hunks)]
    if not selected:
        raise ValueError(f"no hunks selected for {path!r}")
    text = "".join(header + [line for hunk in selected for line in hunk])
    if not text.endswith("\n"):
        text += "\n"
    return text
