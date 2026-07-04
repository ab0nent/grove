"""shadcn/zinc-inspired Textual theme values used by Grove widgets."""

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
BLUE = PRIMARY
CYAN = "#22d3ee"
GREEN = "#6a9f73"
RED = "#ef4444"
YELLOW = "#eab308"
PURPLE = "#a78bfa"

GROVE_DARK_THEME_NAME = "grove-zinc-dark"
GROVE_LIGHT_THEME_NAME = "grove-zinc-light"
GROVE_THEME_NAMES = (GROVE_DARK_THEME_NAME, GROVE_LIGHT_THEME_NAME)


def _variables(
    *,
    bg: str,
    text: str,
    text_muted: str,
    border: str,
    border_focus: str,
    primary_muted: str,
    hover: str,
    scrollbar_bg: str,
    scrollbar: str,
    scrollbar_hover: str,
    text_dim: str,
) -> dict[str, str]:
    return {
        "block-cursor-background": PRIMARY,
        "block-cursor-foreground": text,
        "block-cursor-blurred-background": hover,
        "block-cursor-blurred-text-style": "none",
        "block-hover-background": hover,
        "border": border_focus,
        "border-blurred": border,
        "footer-background": bg,
        "footer-foreground": text_muted,
        "footer-key-background": bg,
        "footer-key-foreground": PRIMARY,
        "footer-description-background": bg,
        "footer-description-foreground": text,
        "input-cursor-background": PRIMARY,
        "input-cursor-foreground": bg,
        "input-selection-background": PRIMARY,
        "input-selection-foreground": text,
        "scrollbar-background": scrollbar_bg,
        "scrollbar-background-active": scrollbar_bg,
        "scrollbar-background-hover": scrollbar_bg,
        "scrollbar": scrollbar,
        "scrollbar-active": scrollbar_hover,
        "scrollbar-hover": scrollbar_hover,
        "scrollbar-corner-color": scrollbar_bg,
    }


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
        border="#e4e4e7",
        border_focus="#d4d4d8",
        primary_muted="#f6d6ca",
        hover="#f4f4f5",
        scrollbar_bg="#fafafa",
        scrollbar="#d4d4d8",
        scrollbar_hover="#a1a1aa",
        text_dim="#71717a",
    ),
)

GROVE_THEMES = (GROVE_DARK_THEME, GROVE_LIGHT_THEME)
