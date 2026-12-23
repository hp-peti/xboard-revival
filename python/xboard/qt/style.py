"""Qt look: Fusion + a dark palette + a stylesheet built from the shared theme tokens."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from ..ui.theme import THEME

MONO = "Menlo, 'SF Mono', 'DejaVu Sans Mono', Consolas, monospace"


def raised(t, state: str) -> str:
    """Vertical gradient for a control lit from above; `state` is a token prefix such as 'raised_hover'."""
    return 'qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 %s, stop:1 %s)' % (t[state + '_top'], t[state + '_bottom'])


def pad(v: int, h: int, sink: int = 0) -> str:
    """Padding with the label moved `sink` px down: buttons that are on sit pressed in, held ones further."""
    return '%dpx %dpx %dpx %dpx' % (v + sink, h, v - sink, h)


def buttons(t) -> str:
    """Push buttons in six states: off/on x normal/hover/held. Off is raised, on is pressed in (same gradient
    direction, weaker). Keep the rule order: held must win over hover. The outline is one colour; widgets.Button
    paints the bevel inside it."""
    return f"""
QPushButton {{ background: {raised(t, 'raised')}; border: 1px solid {t['raised_edge']}; border-radius: 6px;
    padding: {pad(5, 11)}; }}
QPushButton:hover {{ background: {raised(t, 'raised_hover')}; }}
QPushButton:pressed {{ background: {raised(t, 'raised_down')}; border: 1px solid {t['raised_down_edge']};
    padding: {pad(5, 11, 1)}; }}
QPushButton:checked {{ background: {raised(t, 'accent')}; color: {t['on_accent']}; border: 1px solid {t['accent_edge']};
    padding: {pad(5, 11, 1)}; font-weight: 700; }}
QPushButton:checked:hover {{ background: {raised(t, 'accent_hover')}; }}
QPushButton:checked:pressed {{ background: {raised(t, 'accent_down')}; border: 1px solid {t['accent_down_edge']};
    padding: {pad(5, 11, 2)}; }}
QPushButton:disabled {{ color: {t['faint']}; }}
QPushButton#toggle, QPushButton#segment {{ padding: {pad(4, 7)}; font-size: 10px; font-weight: 600; letter-spacing: 0.3px; }}
QPushButton#toggle:pressed, QPushButton#segment:pressed,
QPushButton#toggle:checked, QPushButton#segment:checked {{ padding: {pad(4, 7, 1)}; }}
QPushButton#toggle:checked:pressed, QPushButton#segment:checked:pressed {{ padding: {pad(4, 7, 2)}; }}
QPushButton#segment {{ border-radius: 0px; }}
QPushButton#segment[segment_pos="first"] {{ border-top-left-radius: 6px; border-bottom-left-radius: 6px; }}
QPushButton#segment[segment_pos="last"] {{ border-top-right-radius: 6px; border-bottom-right-radius: 6px; }}
QPushButton#primary {{ border-color: {t['accent']}; color: {t['accent']}; font-weight: 600; }}
QPushButton#store {{ color: {t['danger']}; font-weight: 700; letter-spacing: 1px; }}
QPushButton#store[highlight="true"] {{ background: {raised(t, 'danger')}; color: white; border: 1px solid {t['danger_edge']}; }}
QPushButton#store[highlight="true"]:hover {{ background: {raised(t, 'danger_hover')}; }}
QPushButton#store[highlight="true"]:pressed {{ background: {raised(t, 'danger_down')};
    border: 1px solid {t['danger_down_edge']}; }}

QComboBox {{ background: {t['control']}; border: 1px solid {t['sunken_edge']}; border-radius: 6px; padding: 4px 8px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox:disabled {{ color: {t['faint']}; }}
QComboBox QAbstractItemView {{ background: {t['control']}; border: 1px solid {t['sunken_edge']}; outline: 0;
    padding: 3px; selection-background-color: {t['accent']}; selection-color: {t['on_accent']}; }}
QComboBox QAbstractItemView::item {{ min-height: 22px; padding: 0 6px; border-radius: 4px; }}
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover {{
    background: {t['accent']}; color: {t['on_accent']}; }}
"""


def stylesheet(t=THEME) -> str:
    return f"""
QWidget {{ color: {t['text']}; font-size: 12px; }}
QMainWindow, QWidget#root {{ background: {t['bg']}; }}
QScrollArea, QScrollArea > QWidget > QWidget#page {{ background: transparent; border: none; }}
QWidget#page {{ background: transparent; }}

QFrame#panel {{ background: {t['panel']}; border: 1px solid {t['panel_border']}; border-radius: 10px; }}
QLabel#panelTitle {{ font-size: 12px; font-weight: 700; letter-spacing: 1px; color: {t['text']}; }}
QLabel#caption {{ color: {t['dim']}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#small {{ color: {t['dim']}; font-size: 11px; }}
QLabel#strip_title {{ color: {t['accent']}; font-size: 12px; font-weight: 700; letter-spacing: 0.5px; }}
QLabel#ledText {{ color: {t['dim']}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px; }}
QFrame#vsep, QFrame#hsep {{ background: {t['panel_border']}; border: none; }}

QLabel#lcd, QLabel#lcd_big, QLineEdit#lcd {{
    background: {t['lcd_bg']}; color: {t['lcd_fg']}; border: 1px solid {t['lcd_border']}; border-radius: 5px;
    font-family: {MONO}; selection-background-color: #2f5fbf; }}
QLineEdit#lcd {{ font-size: 12px; padding: 2px 5px; }}
QLabel#lcd_big {{ font-size: 18px; padding: 0px 9px; }}
QLineEdit#lcd:disabled {{ color: #4a6a8a; border-color: #1a2a4a; }}

QLineEdit#knobValue, QSpinBox {{
    background: {t['inset']}; color: {t['text']}; border: 1px solid {t['inset_border']}; border-radius: 4px;
    font-family: {MONO}; font-size: 11px; padding: 0px 1px; selection-background-color: {t['accent']};
    selection-color: {t['on_accent']}; }}
QLineEdit#knobValue:focus, QSpinBox:focus {{ border-color: {t['accent']}; }}
QLineEdit#knobValue:disabled, QSpinBox:disabled {{ color: {t['faint']}; border-color: {t['panel_border']}; }}
{buttons(t)}

QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {t['dim']}; padding: 6px 16px; margin: 0 4px 8px 0;
    border-radius: 8px; font-weight: 600; letter-spacing: 0.5px; }}
QTabBar::tab:selected {{ background: {t['panel']}; color: {t['accent']}; border: 1px solid {t['panel_border']}; }}
QTabBar::tab:hover:!selected {{ color: {t['text']}; }}

QListWidget#patchList {{ background: {t['inset']}; border: 1px solid {t['inset_border']}; border-radius: 6px;
    padding: 4px; font-family: {MONO}; font-size: 12px; outline: none; }}
QListWidget#patchList::item {{ padding: 4px 6px; border-radius: 4px; color: {t['text']}; }}
QListWidget#patchList::item:selected {{ background: {t['accent']}; color: {t['on_accent']}; }}
QListWidget#patchList::item:hover:!selected {{ background: #2a2d33; }}

QPlainTextEdit {{ background: {t['inset']}; border: 1px solid {t['inset_border']}; border-radius: 6px;
    font-family: {MONO}; font-size: 11px; color: #cfd3d8; selection-background-color: {t['accent']}; }}

QStatusBar {{ background: {t['bg']}; color: {t['dim']}; }}
QStatusBar QLabel {{ color: {t['dim']}; }}
QStatusBar::item {{ border: none; }}
QProgressBar {{ background: {t['inset']}; border: 1px solid {t['inset_border']}; border-radius: 4px; max-height: 8px; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 3px; }}
QMenuBar {{ background: {t['bg']}; }}
QMenuBar::item:selected {{ background: {t['control']}; }}
QMenu {{ background: {t['control']}; border: 1px solid {t['control_border']}; }}
QMenu::item:selected {{ background: {t['accent']}; color: {t['on_accent']}; }}
QToolTip {{ background: {t['control']}; color: {t['text']}; border: 1px solid {t['control_border']}; padding: 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['control_border']}; border-radius: 3px; min-height: 30px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['control_border']}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMessageBox {{ background: {t['panel']}; }}
"""


def apply_theme(app: QApplication, t=THEME) -> None:
    app.setStyle('Fusion')
    pal = app.palette()
    for role, key in ((QPalette.Window, 'bg'), (QPalette.Base, 'inset'), (QPalette.AlternateBase, 'panel'),
                      (QPalette.Button, 'control'), (QPalette.Text, 'text'), (QPalette.WindowText, 'text'),
                      (QPalette.ButtonText, 'text'), (QPalette.Highlight, 'accent'),
                      (QPalette.HighlightedText, 'on_accent'), (QPalette.ToolTipBase, 'control'),
                      (QPalette.ToolTipText, 'text'), (QPalette.PlaceholderText, 'faint')):
        pal.setColor(role, QColor(t[key]))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor(t['faint']))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(t['faint']))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(t['faint']))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(t))
