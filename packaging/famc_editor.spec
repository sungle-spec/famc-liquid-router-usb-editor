# PyInstaller spec for the FAMC Liquid Router USB Editor.
#
# Build a standalone, no-terminal app so musicians never touch a venv:
#   pip install pyinstaller
#   pyinstaller packaging/famc_editor.spec        # works from any directory
# This is a ONE-DIR build (fast startup, easy per-OS zipping):
#   dist/famc-lr-editor/                          Linux / Windows folder
#   dist/famc-lr-editor.app                       macOS bundle (BUNDLE below)
# The app starts the local server and auto-opens the browser — identical to
# `python app.py`. Full per-OS build + release steps: docs/BUILDING.md.
#
# The app reads two bundled assets at runtime (resolved via APP_DIR / sys._MEIPASS
# in app.py): vendor/socket.io.min.js and scripts/ARTIFACTS/lr_din_phase1.syx.
#
# REMAINING MANUAL STEPS (not done here — needs the target OS + signing identity):
#   - macOS: codesign + notarize the .app (else Gatekeeper blocks it).
#   - Windows: optionally sign the .exe (else SmartScreen warns).
#   - Test the serial port discovery on each OS with a real device.

import os, re, sys
block_cipher = None
# Repo root = parent of this spec's own directory (SPECPATH is set by PyInstaller),
# so the build works no matter where it's invoked from (CI, repo root, packaging/).
ROOT = os.path.dirname(os.path.abspath(SPECPATH))

# Single source of truth for the version: the APP_VERSION line in app.py.
with open(os.path.join(ROOT, 'app.py'), encoding='utf-8') as f:
    APP_VERSION = re.search(r"^APP_VERSION\s*=\s*'([^']+)'", f.read(), re.M).group(1)

APP_NAME = 'famc-lr-editor'

datas = [
    (os.path.join(ROOT, 'vendor', 'socket.io.min.js'), 'vendor'),
    (os.path.join(ROOT, 'scripts', 'ARTIFACTS', 'lr_din_phase1.syx'), 'scripts/ARTIFACTS'),
]

hiddenimports = [
    'engineio.async_drivers.threading',   # flask-socketio threading mode
    'serial.tools.list_ports',            # cross-platform port discovery
]

a = Analysis(
    [os.path.join(ROOT, 'app.py')],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter'],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,            # no terminal window; the app auto-opens the browser
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    name=APP_NAME,
)

# macOS: wrap as a .app bundle.
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name=f'{APP_NAME}.app',
        bundle_identifier='com.sungle-spec.famc-lr-editor',
        info_plist={
            'LSBackgroundOnly': False,
            'NSHighResolutionCapable': True,
            'CFBundleShortVersionString': APP_VERSION,
            'CFBundleVersion': APP_VERSION,
        },
    )
