# PyInstaller spec for the FAMC Liquid Router USB Editor.
#
# Build a standalone, no-terminal app so musicians never touch a venv:
#   pip install pyinstaller
#   pyinstaller packaging/famc_editor.spec          # run from the repo root
# Output: dist/FAMC-Liquid-Router-Editor(.app on macOS / .exe folder on Windows)
#
# The app reads two bundled assets at runtime (resolved via APP_DIR / sys._MEIPASS
# in app.py): vendor/socket.io.min.js and scripts/ARTIFACTS/lr_din_phase1.syx.
#
# REMAINING MANUAL STEPS (not done here — needs the target OS + signing identity):
#   - macOS: codesign + notarize the .app (else Gatekeeper blocks it).
#   - Windows: build on Windows; optionally sign the .exe.
#   - Test the serial port discovery on each OS with a real device.

import os
block_cipher = None
ROOT = os.path.abspath(os.getcwd())

datas = [
    (os.path.join(ROOT, 'vendor', 'socket.io.min.js'), 'vendor'),
    (os.path.join(ROOT, 'scripts', 'ARTIFACTS', 'lr_din_phase1.syx'), 'scripts/ARTIFACTS'),
]

hiddenimports = [
    'engineio.async_drivers.threading',   # flask-socketio threading mode
    'serial.tools.list_ports',            # cross-platform port discovery
]

a = Analysis(
    ['app.py'],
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
    name='FAMC-Liquid-Router-Editor',
    console=False,            # no terminal window; the app auto-opens the browser
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    name='FAMC-Liquid-Router-Editor',
)

# macOS: wrap as a .app bundle.
import sys
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='FAMC-Liquid-Router-Editor.app',
        bundle_identifier='com.sungle-spec.famc-lr-editor',
        info_plist={'LSBackgroundOnly': False, 'NSHighResolutionCapable': True},
    )
