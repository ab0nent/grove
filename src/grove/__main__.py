"""Entry point for ``python -m grove`` and the PyInstaller/Nuitka builds."""

# Nuitka reads its build options from these comments, so the whole build is
# just `uv run python -m nuitka src/grove/__main__.py` — the grove.spec
# equivalent for the Nuitka build. textual loads the tree-sitter language
# packages with import_module() at runtime (textual/_tree_sitter.py), which
# static analysis can't see — include each explicitly or the Explorer's
# syntax highlighting would fall back to plain text in the binary.
# nuitka-project: --onefile
# nuitka-project: --assume-yes-for-downloads
# nuitka-project: --output-dir=build/nuitka
# nuitka-project: --output-filename=grove-nuitka
# nuitka-project: --include-package-data=textual
# nuitka-project: --include-package=tree_sitter
# nuitka-project: --include-package-data=tree_sitter
# nuitka-project: --include-package=tree_sitter_bash
# nuitka-project: --include-package-data=tree_sitter_bash
# nuitka-project: --include-package=tree_sitter_css
# nuitka-project: --include-package-data=tree_sitter_css
# nuitka-project: --include-package=tree_sitter_go
# nuitka-project: --include-package-data=tree_sitter_go
# nuitka-project: --include-package=tree_sitter_html
# nuitka-project: --include-package-data=tree_sitter_html
# nuitka-project: --include-package=tree_sitter_java
# nuitka-project: --include-package-data=tree_sitter_java
# nuitka-project: --include-package=tree_sitter_javascript
# nuitka-project: --include-package-data=tree_sitter_javascript
# nuitka-project: --include-package=tree_sitter_json
# nuitka-project: --include-package-data=tree_sitter_json
# nuitka-project: --include-package=tree_sitter_markdown
# nuitka-project: --include-package-data=tree_sitter_markdown
# nuitka-project: --include-package=tree_sitter_python
# nuitka-project: --include-package-data=tree_sitter_python
# nuitka-project: --include-package=tree_sitter_regex
# nuitka-project: --include-package-data=tree_sitter_regex
# nuitka-project: --include-package=tree_sitter_rust
# nuitka-project: --include-package-data=tree_sitter_rust
# nuitka-project: --include-package=tree_sitter_sql
# nuitka-project: --include-package-data=tree_sitter_sql
# nuitka-project: --include-package=tree_sitter_toml
# nuitka-project: --include-package-data=tree_sitter_toml
# nuitka-project: --include-package=tree_sitter_xml
# nuitka-project: --include-package-data=tree_sitter_xml
# nuitka-project: --include-package=tree_sitter_yaml
# nuitka-project: --include-package-data=tree_sitter_yaml

from grove.app import main

if __name__ == "__main__":
    main()
