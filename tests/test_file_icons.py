"""File-type icon lookups: emoji by default, Nerd Font glyphs with colors."""

from grove.widgets.file_icons import file_icon, folder_icons


def test_emoji_by_suffix():
    assert file_icon("main.py", nerd=False) == ("🐍 ", None)
    assert file_icon("notes.md", nerd=False) == ("📝 ", None)
    assert file_icon("uv.lock", nerd=False) == ("🔒 ", None)
    assert file_icon("pyproject.toml", nerd=False) == ("🔧 ", None)


def test_unknown_suffix_gets_the_default():
    assert file_icon("mystery.xyz", nerd=False) == ("📄 ", None)
    icon, color = file_icon("mystery.xyz", nerd=True)
    assert icon == "\uf016 "
    assert color is None


def test_special_names_beat_suffixes_case_insensitively():
    assert file_icon(".gitignore", nerd=False) == ("🙈 ", None)
    assert file_icon("Dockerfile", nerd=False) == ("🐳 ", None)
    assert file_icon("Makefile", nerd=False) == ("🔨 ", None)
    # README.md is a readme, not a markdown file — any suffix, any case
    assert file_icon("README.md", nerd=False) == ("📖 ", None)
    assert file_icon("readme.txt", nerd=False) == ("📖 ", None)


def test_nerd_glyphs_carry_colors():
    icon, color = file_icon("main.py", nerd=True)
    assert icon == "\ue73c "
    assert color == "#ffbc03"
    icon, color = file_icon(".gitignore", nerd=True)
    assert icon == "\ue702 "
    assert color == "#f14e32"


def test_folder_icons():
    assert folder_icons(nerd=False) == ("📁 ", "📂 ")
    assert folder_icons(nerd=True) == ("\uf07b ", "\uf07c ")
    # empty folders: outline glyphs in Nerd Font mode; emoji has no variant,
    # so the tree's dim "(empty)" label suffix carries the signal there
    assert folder_icons(nerd=True, empty=True) == ("\uf114 ", "\uf115 ")
    assert folder_icons(nerd=False, empty=True) == ("📁 ", "📂 ")


def test_icons_end_with_a_separator_space():
    for name in ("main.py", "a.tar", "x", ".gitignore"):
        for nerd in (False, True):
            assert file_icon(name, nerd=nerd)[0].endswith(" ")
