"""Textual theme values used by Grove widgets."""

from textual.theme import Theme

BG = "#09090b"
PANEL = "#111113"
PANEL_ALT = "#18181b"
BORDER = "#27272a"
BORDER_FOCUS = "#3f3f46"
TEXT = "#fafafa"
TEXT_MUTED = "#a1a1aa"
TEXT_DIM = "#71717a"
PRIMARY = "#d97757"
PRIMARY_MUTED = "#4a241b"
SELECTION = PRIMARY
SELECTION_MUTED = PRIMARY_MUTED
BLUE = "#60a5fa"
CYAN = "#22d3ee"
GREEN = "#6a9f73"
RED = "#ef4444"
YELLOW = "#eab308"
PURPLE = "#a78bfa"

STATUS_STYLE_KEYS = {
    "A": "status-added",
    "M": "status-modified",
    "D": "status-deleted",
    "R": "status-renamed",
    "C": "status-renamed",
    "T": "status-typechange",
    "?": "status-untracked",
    "U": "status-conflict",
}
GRAPH_LANE_KEYS = (
    "graph-lane-1",
    "graph-lane-2",
    "graph-lane-3",
    "graph-lane-4",
    "graph-lane-5",
    "graph-lane-6",
    "graph-lane-7",
)

GROVE_DARK_THEME_NAME = "grove-zinc-dark"
GROVE_LIGHT_THEME_NAME = "grove-zinc-light"
GROVE_DRACULA_THEME_NAME = "Dracula"
GROVE_SUPER_DARK_THEME_NAME = "Super Dark"
GROVE_MATERIAL_THEME_NAME = "Material"


def _variables(
    *,
    bg: str,
    text: str,
    text_muted: str,
    primary: str,
    border: str,
    border_focus: str,
    primary_muted: str,
    hover: str,
    scrollbar_bg: str,
    scrollbar: str,
    scrollbar_hover: str,
    text_dim: str,
    status_modified: str = BLUE,
    status_added: str = GREEN,
    status_deleted: str = RED,
    status_renamed: str = CYAN,
    status_typechange: str = PURPLE,
    status_untracked: str = YELLOW,
    status_conflict: str = RED,
    graph_lanes: tuple[str, ...] = (
        PRIMARY,
        GREEN,
        PURPLE,
        CYAN,
        YELLOW,
        RED,
        "#8fb3a2",
    ),
) -> dict[str, str]:
    variables = {
        "block-cursor-background": primary,
        "block-cursor-foreground": text,
        "block-cursor-blurred-background": hover,
        "block-cursor-blurred-text-style": "none",
        "block-hover-background": hover,
        "border": border_focus,
        "border-blurred": border,
        "footer-background": bg,
        "footer-foreground": text_muted,
        "footer-key-background": bg,
        "footer-key-foreground": primary,
        "footer-description-background": bg,
        "footer-description-foreground": text,
        "input-cursor-background": primary,
        "input-cursor-foreground": bg,
        "input-selection-background": primary,
        "input-selection-foreground": text,
        "scrollbar-background": scrollbar_bg,
        "scrollbar-background-active": scrollbar_bg,
        "scrollbar-background-hover": scrollbar_bg,
        "scrollbar": scrollbar,
        "scrollbar-active": scrollbar_hover,
        "scrollbar-hover": scrollbar_hover,
        "scrollbar-corner-color": scrollbar_bg,
        "status-modified": status_modified,
        "status-added": status_added,
        "status-deleted": status_deleted,
        "status-renamed": status_renamed,
        "status-typechange": status_typechange,
        "status-untracked": status_untracked,
        "status-conflict": status_conflict,
    }
    variables.update(
        {key: graph_lanes[index % len(graph_lanes)] for index, key in enumerate(GRAPH_LANE_KEYS)}
    )
    return variables


def theme_variable(theme: Theme, key: str) -> str:
    return theme.variables[key]


def primary_style(theme: Theme) -> str:
    return theme.primary


def status_style(theme: Theme, status: str, default: str = "") -> str:
    key = STATUS_STYLE_KEYS.get(status)
    return theme.variables.get(key, default) if key else default


def graph_lane_color(theme: Theme, lane: int) -> str:
    key = GRAPH_LANE_KEYS[lane % len(GRAPH_LANE_KEYS)]
    return theme_variable(theme, key)


GROVE_DARK_THEME = Theme(
    name=GROVE_DARK_THEME_NAME,
    primary=PRIMARY,
    secondary=PRIMARY_MUTED,
    accent=PRIMARY,
    warning=YELLOW,
    error=RED,
    success=GREEN,
    foreground=TEXT,
    background=BG,
    surface=PANEL,
    panel=PANEL_ALT,
    boost=PANEL_ALT,
    dark=True,
    variables=_variables(
        bg=BG,
        text=TEXT,
        text_muted=TEXT_MUTED,
        primary=PRIMARY,
        border=BORDER,
        border_focus=BORDER_FOCUS,
        primary_muted=PRIMARY_MUTED,
        hover=PANEL_ALT,
        scrollbar_bg=BG,
        scrollbar="#3f3f46",
        scrollbar_hover="#52525b",
        text_dim=TEXT_DIM,
    ),
)

GROVE_LIGHT_THEME = Theme(
    name=GROVE_LIGHT_THEME_NAME,
    primary=PRIMARY,
    secondary="#f6d6ca",
    accent=PRIMARY,
    warning="#ca8a04",
    error="#dc2626",
    success="#2f7d46",
    foreground="#18181b",
    background="#fafafa",
    surface="#ffffff",
    panel="#f4f4f5",
    boost="#f4f4f5",
    dark=False,
    variables=_variables(
        bg="#fafafa",
        text="#18181b",
        text_muted="#52525b",
        primary=PRIMARY,
        border="#e4e4e7",
        border_focus="#d4d4d8",
        primary_muted="#f6d6ca",
        hover="#f4f4f5",
        scrollbar_bg="#fafafa",
        scrollbar="#d4d4d8",
        scrollbar_hover="#a1a1aa",
        text_dim="#71717a",
        status_modified="#2563eb",
    ),
)

GROVE_DRACULA_THEME = Theme(
    name=GROVE_DRACULA_THEME_NAME,
    primary="#bd93f9",
    secondary="#44475a",
    accent="#bd93f9",
    warning="#f1fa8c",
    error="#ff5555",
    success="#50fa7b",
    foreground="#f8f8f2",
    background="#282a36",
    surface="#21222c",
    panel="#343746",
    boost="#343746",
    dark=True,
    variables=_variables(
        bg="#282a36",
        text="#f8f8f2",
        text_muted="#b6b6c2",
        primary="#bd93f9",
        border="#44475a",
        border_focus="#6272a4",
        primary_muted="#3d3156",
        hover="#343746",
        scrollbar_bg="#282a36",
        scrollbar="#44475a",
        scrollbar_hover="#6272a4",
        text_dim="#85859b",
        status_modified="#ffb86c",
        status_added="#50fa7b",
        status_deleted="#ff5555",
        status_renamed="#8be9fd",
        status_typechange="#bd93f9",
        status_untracked="#f1fa8c",
        status_conflict="#ff5555",
        graph_lanes=(
            "#bd93f9",
            "#50fa7b",
            "#ff79c6",
            "#8be9fd",
            "#f1fa8c",
            "#ff5555",
            "#ffb86c",
        ),
    ),
)

GROVE_SUPER_DARK_THEME = Theme(
    name=GROVE_SUPER_DARK_THEME_NAME,
    primary="#525252",
    secondary="#171717",
    accent="#404040",
    warning="#d4d4d4",
    error="#fafafa",
    success="#e5e5e5",
    foreground="#fafafa",
    background="#000000",
    surface="#030303",
    panel="#0a0a0a",
    boost="#171717",
    dark=True,
    variables=_variables(
        bg="#000000",
        text="#fafafa",
        text_muted="#a3a3a3",
        primary="#525252",
        border="#262626",
        border_focus="#404040",
        primary_muted="#171717",
        hover="#171717",
        scrollbar_bg="#000000",
        scrollbar="#262626",
        scrollbar_hover="#404040",
        text_dim="#737373",
        status_modified="#d4d4d4",
        status_added="#e5e5e5",
        status_deleted="#737373",
        status_renamed="#f5f5f5",
        status_typechange="#a3a3a3",
        status_untracked="#d4d4d4",
        status_conflict="#fafafa",
        graph_lanes=(
            "#fafafa",
            "#d4d4d4",
            "#a3a3a3",
            "#737373",
            "#525252",
            "#404040",
            "#262626",
        ),
    ),
)

GROVE_MATERIAL_THEME = Theme(
    name=GROVE_MATERIAL_THEME_NAME,
    primary="#89b4ff",
    secondary="#4f5f7a",
    accent="#80d8ff",
    warning="#ffcc80",
    error="#ffb4ab",
    success="#8ee9a7",
    foreground="#e3e7ef",
    background="#101418",
    surface="#131820",
    panel="#1b2028",
    boost="#222832",
    dark=True,
    variables=_variables(
        bg="#101418",
        text="#e3e7ef",
        text_muted="#aeb8c6",
        primary="#89b4ff",
        border="#2b313b",
        border_focus="#4f5f7a",
        primary_muted="#1e304f",
        hover="#222832",
        scrollbar_bg="#101418",
        scrollbar="#2b313b",
        scrollbar_hover="#4f5f7a",
        text_dim="#7e8794",
        status_modified="#89b4ff",
        status_added="#8ee9a7",
        status_deleted="#ff6b6b",
        status_renamed="#80d8ff",
        status_typechange="#c7b6ff",
        status_untracked="#f6d365",
        status_conflict="#ff8a80",
        graph_lanes=(
            "#89b4ff",
            "#8ee9a7",
            "#c7b6ff",
            "#80d8ff",
            "#f6d365",
            "#ff8a80",
            "#ffb86b",
        ),
    ),
)

GROVE_THEMES = (
    GROVE_DARK_THEME,
    GROVE_LIGHT_THEME,
    GROVE_DRACULA_THEME,
    GROVE_SUPER_DARK_THEME,
    GROVE_MATERIAL_THEME,
)
GROVE_THEME_NAMES = tuple(theme.name for theme in GROVE_THEMES)
GROVE_THEME_LABELS = {
    GROVE_DARK_THEME_NAME: "Zinc Dark",
    GROVE_LIGHT_THEME_NAME: "Zinc Light",
    GROVE_DRACULA_THEME_NAME: "Dracula",
    GROVE_SUPER_DARK_THEME_NAME: "Super Dark",
    GROVE_MATERIAL_THEME_NAME: "Material",
}
