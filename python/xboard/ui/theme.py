"""Colour tokens shared by the front ends (layout nodes refer to them by name, e.g. accent="zone2")."""
from __future__ import annotations

THEME = {
    # surfaces
    'bg': '#17181b',
    'panel': '#222429',
    'panel_border': '#2f3238',
    'inset': '#1a1c20',
    'inset_border': '#33373e',
    'control': '#2d3036',
    'control_border': '#3a3e45',
    'control_hover': '#555b64',
    # raised buttons, lit from above: gradient top/bottom per state and a one-colour outline (the bevel inside
    # it is painted, so light and shade fade around the corners)
    'raised_top': '#3a3e45', 'raised_bottom': '#272a2f',
    'raised_hover_top': '#41454d', 'raised_hover_bottom': '#2c2f35',
    'raised_down_top': '#313439', 'raised_down_bottom': '#26282d',
    'raised_edge': '#16171a', 'raised_down_edge': '#17181b',
    'accent_top': '#f7b153', 'accent_bottom': '#ea962c', 'accent_edge': '#b8761f',
    'accent_hover_top': '#f9ba62', 'accent_hover_bottom': '#ee9d36',
    'accent_down_top': '#eca447', 'accent_down_bottom': '#dc8a24', 'accent_down_edge': '#a3651a',
    'danger_top': '#ed5e63', 'danger_bottom': '#da3c41', 'danger_edge': '#a83236',
    'danger_hover_top': '#f1686d', 'danger_hover_bottom': '#df464b',
    'danger_down_top': '#e2555a', 'danger_down_bottom': '#c93439', 'danger_down_edge': '#902a2e',
    # sunken fields (drop-downs): flat fill, one-colour outline (the inset inside it is painted)
    'sunken_edge': '#16171a',
    # text
    'text': '#e6e6e6',
    'dim': '#8a8f98',
    'faint': '#5a5f66',
    'on_accent': '#1a1a1a',
    # signal colours
    'accent': '#f2a33a',
    'danger': '#e5484d',
    'ok': '#46c26b',
    'led_off': '#3a3d43',
    # the Xboard's blue display
    'lcd_bg': '#0c1630',
    'lcd_fg': '#9fd0ff',
    'lcd_border': '#1f3a78',
    # knobs
    'knob_body_top': '#3a3e45',
    'knob_body_bottom': '#1d2024',
    'knob_track': '#101114',
    'knob_pointer': '#f4f4f4',
    # piano
    'key_white': '#f2f2f0',
    'key_white_shade': '#d9d9d6',
    'key_white_off': '#8d9095',
    'key_black': '#1b1c1f',
    'key_black_top': '#3a3c40',
    'key_black_off': '#45474c',
    # zones
    'zone0': '#e8a33d',
    'zone1': '#4fa3e0',
    'zone2': '#7bc96f',
    'zone3': '#d46ab0',
}


def color(token: str) -> str:
    """A theme token's colour; anything that is not a token (e.g. '#ff0000') is returned unchanged."""
    return THEME.get(token, token)
