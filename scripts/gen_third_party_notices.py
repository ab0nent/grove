"""Regenerate THIRD_PARTY_NOTICES.md from the license texts shipped by each
runtime dependency in the active environment.

Run after changing runtime dependencies:

    uv run python scripts/gen_third_party_notices.py

Only *distributed* dependencies are listed — the runtime closure that ships in a
Grove install or the compiled single-file binary. Dependencies used only to
develop, test, or build Grove (pytest, ruff, PyInstaller, Nuitka, …) are not
distributed and are intentionally excluded.
"""

from __future__ import annotations

import pathlib
import re

# Runtime (distributed) dependency closure, roughly in dependency order.
RUNTIME = [
    "textual", "rich", "pygments", "markdown-it-py", "mdit-py-plugins", "mdurl",
    "linkify-it-py", "uc-micro-py", "platformdirs", "typing-extensions", "wcwidth",
    "tree-sitter", "tree-sitter-bash", "tree-sitter-css", "tree-sitter-go",
    "tree-sitter-html", "tree-sitter-java", "tree-sitter-javascript", "tree-sitter-json",
    "tree-sitter-markdown", "tree-sitter-python", "tree-sitter-regex", "tree-sitter-rust",
    "tree-sitter-sql", "tree-sitter-toml", "tree-sitter-xml", "tree-sitter-yaml",
    "httpx", "httpcore", "h11", "anyio", "idna", "certifi", "pyte",
]

# License classifiers are often blank/ambiguous in metadata; pin the ones that
# aren't plain MIT so the summary table is correct.
SPDX = {
    "certifi": "MPL-2.0", "pyte": "LGPL-3.0-only", "httpx": "BSD-3-Clause",
    "httpcore": "BSD-3-Clause", "idna": "BSD-3-Clause", "anyio": "MIT",
    "pygments": "BSD-2-Clause", "typing-extensions": "PSF-2.0",
}

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = list((ROOT / ".venv").rglob("*.dist-info"))


def find(pkg: str) -> pathlib.Path | None:
    norm = pkg.lower().replace("-", "_")
    for d in SITE:
        n = d.name.lower()
        if n.startswith(norm + "-") or n.startswith(pkg.lower() + "-"):
            return d
    return None


def version_of(dist: pathlib.Path) -> str:
    meta = (dist / "METADATA").read_text(errors="replace")
    m = re.search(r"^Version: (.+)$", meta, re.M)
    return m.group(1) if m else "?"


def license_files(dist: pathlib.Path) -> list[pathlib.Path]:
    return [
        f for f in sorted(dist.rglob("*"))
        if f.is_file()
        and re.search(r"(license|licence|copying)", f.name, re.I)
        and f.name != "METADATA"
    ]


def main() -> None:
    rows = []
    for pkg in RUNTIME:
        dist = find(pkg)
        if dist is None:
            raise SystemExit(f"dependency not installed: {pkg} (run `uv sync` first)")
        rows.append((pkg, version_of(dist), SPDX.get(pkg, "MIT"), dist))

    out: list[str] = []
    out.append("# Third-Party Notices\n")
    out.append(
        "Grove is distributed under the MIT License (see `LICENSE.md`). When Grove is "
        "redistributed — as a Python package or as a compiled single-file binary — it "
        "includes, links against, or bundles the third-party open-source components listed "
        "below. Each remains under its own license, and the full text of every such license "
        "is reproduced verbatim in this file to satisfy those licenses' attribution "
        "requirements.\n"
    )
    out.append(
        "This file is generated. To regenerate after changing dependencies, run "
        "`uv run python scripts/gen_third_party_notices.py`.\n"
    )
    out.append("## LGPL compliance — pyte\n")
    out.append(
        "Grove uses **pyte** (LGPL-3.0) for its terminal emulation. When Grove is distributed "
        "as a compiled single-file binary (built with PyInstaller, see `grove.spec`), pyte is "
        "bundled into that binary. As required by the LGPL, recipients may modify and relink "
        "pyte: Grove is free software whose complete corresponding source is published at "
        "https://github.com/ab0nent/grove, and the binary can be rebuilt — with a modified "
        "pyte — by installing the sources and running the documented build (`uv sync` then "
        "`uv run pyinstaller grove.spec`), which links against whatever version of pyte is "
        "installed in the environment. Installing Grove from source (`uv sync` / `pip "
        "install`) keeps pyte as a separately installed, independently replaceable package. A "
        "copy of the GNU LGPL v3 (and the GNU GPL v3 it incorporates by reference) is included "
        "in pyte's license text below.\n"
    )
    out.append("## Components\n")
    out.append("| Component | Version | License |")
    out.append("| --- | --- | --- |")
    for pkg, ver, lic, _ in rows:
        out.append(f"| {pkg} | {ver} | {lic} |")
    out.append("")
    out.append(
        "Dependencies used only to develop, test, or build Grove (pytest, ruff, PyInstaller, "
        "Nuitka, and their transitive dependencies) are **not** distributed with Grove and are "
        "therefore not listed here.\n"
    )
    out.append("---\n")
    out.append("## Full license texts\n")
    for pkg, ver, lic, dist in rows:
        out.append(f"\n### {pkg} {ver} — {lic}\n")
        for lf in license_files(dist):
            out.append("```")
            out.append(lf.read_text(errors="replace").strip())
            out.append("```\n")

    target = ROOT / "THIRD_PARTY_NOTICES.md"
    target.write_text("\n".join(out))
    print(f"wrote {target} ({target.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
