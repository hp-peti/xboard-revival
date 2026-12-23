#!/usr/bin/env python3
"""
Build a double-clickable macOS app ("Xboard Revival.app") that starts the PySide6 editor from this checkout.

Run it with the Python that runs the editor (the venv or conda env with PySide6 and python-rtmidi):

    python apps/make_macos_app.py                       # -> ~/Applications/Xboard Revival.app
    python apps/make_macos_app.py --dest /Applications
    python apps/make_macos_app.py -- --sim              # args after -- are passed to the app on every launch

The app is a small launcher, not a standalone copy: it runs apps/xboard_qt.py from this checkout with this
Python, so edits to the checkout take effect on the next launch. Rerun the script after moving the checkout
or recreating the environment. The app's output goes to ~/Library/Logs/<app name>.log.

How it gets its own Dock icon and menu-bar name: Contents/MacOS/python is a symlink to the real interpreter
binary, so macOS sees the running interpreter as part of the app bundle. PYTHONEXECUTABLE then tells Python
which environment it belongs to. If that check fails for some interpreter, the launcher runs the interpreter
directly instead (it works, but the Dock shows it as Python).
"""
from __future__ import annotations

import argparse
import math
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_SCRIPT = ROOT / 'apps' / 'xboard_qt.py'
BUNDLE_ID = 'local.xboard-revival'
LAUNCHER = 'xboard-revival'
LSREGISTER = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework'
              '/Support/lsregister')


def interpreter_binary() -> Path:
    """The Mach-O file that actually runs this Python, skipping venv links and framework stubs."""
    fw = sysconfig.get_config_var('PYTHONFRAMEWORK')
    if fw:   # framework build (python.org, Homebrew): bin/python3.x is a stub that re-executes Python.app
        app_bin = Path(sys.base_prefix) / 'Resources' / 'Python.app' / 'Contents' / 'MacOS' / fw
        if app_bin.exists():
            return app_bin
    return Path(getattr(sys, '_base_executable', sys.executable))


def render_icon(icns: Path) -> bool:
    """Draw the icon (an amber knob over piano keys on a dark tile) with Qt and convert it with iconutil."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path.insert(0, str(ROOT / 'python'))
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen
    from xboard.ui.piano import BLACK_LENGTH, Keyboard
    from xboard.ui.theme import THEME as T

    _app = QGuiApplication.instance() or QGuiApplication([])   # QPainter needs one

    def render(px: int) -> QImage:
        img = QImage(px, px, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(px / 1024, px / 1024)
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(100, 100, 824, 824), 185, 185)       # macOS icon grid: 824 px tile
        grad = QLinearGradient(0, 100, 0, 924)
        grad.setColorAt(0, QColor('#2a2d33'))
        grad.setColorAt(1, QColor('#141518'))
        p.fillPath(tile, grad)
        p.setClipPath(tile)

        # one octave of keys along the bottom, with real proportions
        kb = Keyboard(60, 71)
        left, top, width, height = 150.0, 600.0, 724.0, 300.0
        u = width / kb.width
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#0b0c0e'))
        p.drawRect(QRectF(left - 6, top - 6, width + 12, height + 40))
        for k in kb.keys:
            if not k.black:
                r = QRectF(left + k.x * u + 3, top, u - 6, height)
                g = QLinearGradient(0, r.top(), 0, r.bottom())
                if k.note == 64:
                    g.setColorAt(0, QColor(T['accent']).darker(115))
                    g.setColorAt(1, QColor(T['accent']))
                else:
                    g.setColorAt(0, QColor(T['key_white_shade']))
                    g.setColorAt(0.15, QColor(T['key_white']))
                    g.setColorAt(1, QColor(T['key_white']))
                path = QPainterPath()
                path.addRoundedRect(r, 14, 14)
                p.fillPath(path, g)
        for k in kb.keys:
            if k.black:
                r = QRectF(left + k.x * u, top, k.width * u, height * BLACK_LENGTH)
                g = QLinearGradient(0, r.top(), 0, r.bottom())
                g.setColorAt(0, QColor(T['key_black']))
                g.setColorAt(0.85, QColor(T['key_black_top']))
                g.setColorAt(1, QColor(T['key_black']))
                path = QPainterPath()
                path.addRoundedRect(r, 10, 10)
                p.fillPath(path, g)
        shade = QLinearGradient(0, top, 0, top + 26)
        shade.setColorAt(0, QColor(0, 0, 0, 160))
        shade.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(QRectF(left, top, width, 26), shade)

        # the knob: track, amber value arc, body, pointer
        c, ring = QPointF(512, 345), 170.0
        rect = QRectF(c.x() - ring, c.y() - ring, 2 * ring, 2 * ring)
        pen = QPen(QColor(T['knob_track']), 40)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, 225 * 16, -270 * 16)
        pen = QPen(QColor(T['accent']), 40)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, 225 * 16, -200 * 16)
        body = QLinearGradient(0, c.y() - 120, 0, c.y() + 120)
        body.setColorAt(0, QColor('#4a4f57'))
        body.setColorAt(1, QColor('#1b1d21'))
        p.setPen(QPen(QColor('#0b0c0e'), 6))
        p.setBrush(body)
        p.drawEllipse(c, 118, 118)
        pen = QPen(QColor(T['knob_pointer']), 24)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        a = math.radians(225 - 200)
        p.drawLine(QPointF(c.x() + math.cos(a) * 30, c.y() - math.sin(a) * 30),
                   QPointF(c.x() + math.cos(a) * 92, c.y() - math.sin(a) * 92))
        p.end()
        return img

    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / 'AppIcon.iconset'
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            render(size).save(str(iconset / f'icon_{size}x{size}.png'))
            render(size * 2).save(str(iconset / f'icon_{size}x{size}@2x.png'))
        r = subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o', str(icns)],
                           capture_output=True, text=True, check=False)
    if r.returncode:
        print(f'warning: iconutil failed, the app gets the default icon: {r.stderr.strip()}')
    return r.returncode == 0


def launcher_script(name: str, python_exe: str, in_bundle: bool, app_args: list) -> str:
    q = shlex.quote
    title = name.replace('\\', '\\\\').replace('"', '\\"')
    alert = (f'display alert "{title}" message "The Python environment or the xboard-revival checkout '
             f'was moved. Rerun apps/make_macos_app.py."')
    if in_bundle:
        check = '[ ! -e "$HERE/python" ] || '
        run = 'export PYTHONEXECUTABLE="$PYTHON_EXE"\nexec "$HERE/python"'
    else:
        check, run = '', 'exec "$PYTHON_EXE"'
    return f"""#!/bin/bash
# Generated by apps/make_macos_app.py. Rerun it after moving the checkout or the environment.
APP_SCRIPT={q(str(APP_SCRIPT))}
PYTHON_EXE={q(python_exe)}
LOG="$HOME/Library/Logs/"{q(name + '.log')}
HERE="$(cd "$(dirname "$0")" && pwd)"
if {check}[ ! -e "$PYTHON_EXE" ] || [ ! -f "$APP_SCRIPT" ]; then
    osascript -e {q(alert)} >/dev/null 2>&1
    exit 1
fi
mkdir -p "$(dirname "$LOG")"
if [ -f "$LOG" ] && [ "$(stat -f %z "$LOG")" -gt 1048576 ]; then mv -f "$LOG" "$LOG.1"; fi
echo "=== $(date '+%F %T') starting $APP_SCRIPT" >>"$LOG"
export PYTHONUNBUFFERED=1
{run} "$APP_SCRIPT" {' '.join(q(a) for a in app_args)} "$@" >>"$LOG" 2>&1
"""


def works_in_bundle(bundle: Path, python_exe: str) -> bool:
    """True if the interpreter run from inside the bundle finds this environment and PySide6."""
    env = dict(os.environ, PYTHONEXECUTABLE=python_exe)
    r = subprocess.run([str(bundle / 'Contents' / 'MacOS' / 'python'), '-c',
                        'import sys, PySide6.QtWidgets; print(sys.prefix)'],
                       env=env, capture_output=True, text=True, check=False)
    return r.returncode == 0 and Path(r.stdout.strip()).resolve() == Path(sys.prefix).resolve()


def build(dest: Path, name: str, app_args: list, register: bool = True) -> Path:
    bundle = dest / f'{name}.app'
    if bundle.exists():
        info = bundle / 'Contents' / 'Info.plist'
        try:
            ours = plistlib.loads(info.read_bytes()).get('CFBundleIdentifier') == BUNDLE_ID
        except (OSError, plistlib.InvalidFileException):
            ours = False
        if not ours:
            sys.exit(f'error: {bundle} exists and was not made by this script; pick another --name or --dest')
        shutil.rmtree(bundle)

    macos, resources = bundle / 'Contents' / 'MacOS', bundle / 'Contents' / 'Resources'
    macos.mkdir(parents=True)
    resources.mkdir()
    has_icon = render_icon(resources / 'AppIcon.icns')
    info = {
        'CFBundleName': name,
        'CFBundleDisplayName': name,
        'CFBundleIdentifier': BUNDLE_ID,
        'CFBundleExecutable': LAUNCHER,
        'CFBundlePackageType': 'APPL',
        'CFBundleShortVersionString': '1.0',
        'CFBundleVersion': '1',
        'LSMinimumSystemVersion': '11.0',
        'LSApplicationCategoryType': 'public.app-category.music',
        'NSHighResolutionCapable': True,
    }
    if has_icon:
        info['CFBundleIconFile'] = 'AppIcon'
    (bundle / 'Contents' / 'Info.plist').write_bytes(plistlib.dumps(info))

    python_exe = sys.executable
    (macos / 'python').symlink_to(interpreter_binary())
    in_bundle = works_in_bundle(bundle, python_exe)
    if not in_bundle:
        (macos / 'python').unlink()
        print("note: this Python can't run from inside the app bundle; the launcher will run it directly "
              '(the Dock then shows it as Python)')
    launcher = macos / LAUNCHER
    launcher.write_text(launcher_script(name, python_exe, in_bundle, app_args))
    launcher.chmod(0o755)

    if register and os.path.exists(LSREGISTER):   # refresh Launch Services so Finder and the Dock pick up the icon
        subprocess.run([LSREGISTER, '-f', str(bundle)], capture_output=True, check=False)
    return bundle


def main():
    argv = sys.argv[1:]
    app_args = argv[argv.index('--') + 1:] if '--' in argv else []
    argv = argv[:argv.index('--')] if '--' in argv else argv
    ap = argparse.ArgumentParser(
        description='Build a macOS app that starts the Xboard Revival editor with this Python.',
        epilog='Arguments after -- are passed to the app on every launch, e.g. -- --sim.')
    ap.add_argument('--dest', type=Path, default=Path.home() / 'Applications',
                    help='folder to put the app in (default: ~/Applications)')
    ap.add_argument('--name', default='Xboard Revival', help='app name (default: Xboard Revival)')
    a = ap.parse_args(argv)

    if sys.platform != 'darwin':
        sys.exit('error: this builds a macOS app; on Linux run apps/xboard_qt.py (or xboard-qt) directly')
    try:
        import PySide6  # noqa: F401
    except ImportError:
        sys.exit(f'error: PySide6 is not installed for {sys.executable}\n'
                 'run this script with the Python you use for the editor, or: pip install "./python[all]"')
    try:
        import rtmidi  # noqa: F401
    except ImportError:
        print('warning: python-rtmidi is missing, so the app can only use the simulated Xboard '
              '(pip install "./python[all]")')

    dest = a.dest.expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    bundle = build(dest, a.name, app_args)
    print(f'built {bundle}\n  python: {sys.executable}\n  log:    ~/Library/Logs/{a.name}.log')
    print(f'open it from Spotlight or Finder, or: open -a "{bundle}"')


if __name__ == '__main__':
    main()
