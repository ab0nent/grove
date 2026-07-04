# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the single-file grove binary: uv run pyinstaller grove.spec
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = []
tmp_ret = collect_all('textual')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# textual loads the tree-sitter language packages with import_module() at
# runtime (textual/_tree_sitter.py), which PyInstaller's static analysis
# can't see — collect them explicitly or the Explorer's syntax highlighting
# would fall back to plain text in the binary
for _ts_module in (
    'tree_sitter', 'tree_sitter_bash', 'tree_sitter_css', 'tree_sitter_go',
    'tree_sitter_html', 'tree_sitter_java', 'tree_sitter_javascript',
    'tree_sitter_json', 'tree_sitter_markdown', 'tree_sitter_python',
    'tree_sitter_regex', 'tree_sitter_rust', 'tree_sitter_sql',
    'tree_sitter_toml', 'tree_sitter_xml', 'tree_sitter_yaml',
):
    tmp_ret = collect_all(_ts_module)
    datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['src/grove/__main__.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='grove',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
