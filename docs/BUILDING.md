# Building the desktop apps (macOS / Linux / Windows)

The desktop builds are the **same app as the web version** — PyInstaller freezes
`app.py` (server + embedded UI + bundled assets) into a no-terminal executable that
starts the local server and auto-opens your browser. One codebase, three binaries.

PyInstaller **cannot cross-compile**: each OS's binary must be built on that OS.
The GitHub Actions workflow does all three; locally you can only build for the OS
you're on.

## CI builds (recommended)

`.github/workflows/build.yml` builds all three platforms:

- **On demand:** GitHub → Actions → *Build desktop apps* → *Run workflow*. Download
  the three artifacts from the run page (or `gh run download`). Artifacts are kept
  7 days and count against the account's Actions **storage quota** — if uploads fail
  with "storage quota has been hit", wait for the 6–12-hourly recalculation or use
  the tag/release path (release assets are free on public repos and bypass the quota).
- **Release:** push a version tag and the archives are attached to a GitHub Release:

  ```bash
  # bump APP_VERSION in app.py first — the spec and CI read it from there
  git tag v1.0.0 && git push --tags
  ```

Each job gates on `pytest tests/` before building. Python is pinned to 3.11 on the
runners. Artifacts:

| OS | Artifact | Contents |
|---|---|---|
| macOS (arm64) | `famc-lr-editor-<ver>-macos-arm64.zip` | `famc-lr-editor.app` + LICENSE + guides |
| Linux (x86_64) | `famc-lr-editor-<ver>-linux-x86_64.tar.gz` | `famc-lr-editor/` folder (run `./famc-lr-editor`) |
| Windows (x86_64) | `famc-lr-editor-<ver>-windows-x86_64.zip` | `famc-lr-editor/` folder (run `famc-lr-editor.exe`) |

## Local build

```bash
pip install -r requirements.txt pyinstaller
pyinstaller packaging/famc_editor.spec      # works from any directory
```

Output lands in `dist/`: `famc-lr-editor.app` on macOS, a `famc-lr-editor/` folder
elsewhere. It's a **one-dir** build (fast startup; zip the folder to distribute).
The spec resolves paths from its own location and parses `APP_VERSION` out of
`app.py`, so no environment setup is needed.

Runtime knobs (same as running from source): `FAMC_PORT` (default 5005 — the
CSRF/origin guards follow it), `FAMC_HOST` (default 127.0.0.1; changing it exposes
your hardware to the network), `FAMC_NO_BROWSER=1` (don't auto-open a browser).
Launching a second copy while one is running just fronts the running instance.

## Signing (manual — needs identities)

CI ships **unsigned** binaries. Users get past the warnings with right-click → Open
(macOS Gatekeeper) or "More info" → "Run anyway" (Windows SmartScreen). To sign:

- **macOS** (needs an Apple Developer ID):

  ```bash
  codesign --deep --force --options runtime \
      --sign "Developer ID Application: YOUR NAME (TEAMID)" dist/famc-lr-editor.app
  ditto -c -k --keepParent dist/famc-lr-editor.app famc-lr-editor.zip
  xcrun notarytool submit famc-lr-editor.zip --keychain-profile famc --wait
  xcrun stapler staple dist/famc-lr-editor.app
  ```

- **Windows** (needs a code-signing certificate):

  ```powershell
  signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
      dist\famc-lr-editor\famc-lr-editor.exe
  ```

- **Linux:** no signing convention — the tar.gz is fine as-is.

## Per-OS runtime notes

- **macOS:** requires the one-time EEPROM PID change (USER_GUIDE §2) so Apple's
  in-box FTDI driver exposes `/dev/cu.usbserial-*`. Apple Silicon and Intel need
  separate builds (CI currently builds arm64; add a `macos-13` matrix entry for
  Intel if needed).
- **Linux:** the in-kernel `ftdi_sio` driver exposes `/dev/ttyUSB*`, but your user
  needs permission: `sudo usermod -a -G dialout $USER` (log out/in), or a udev rule.
  At FAMC's custom PID you may also need
  `echo 0403 87c1 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id` — doing
  the EEPROM step once (to PID 0x6015) avoids that permanently.
- **Windows:** FTDI's VCP driver enumerates a COM port. If the device is still at
  FAMC's custom PID it may need a driver hint; the EEPROM step can be done with
  FTDI's free FT_Prog GUI instead of the Python wizard (see FORUM_POST.md).
- **Hardware verification status:** macOS is tested against a real Router (fw
  v1.89); Windows/Linux port discovery is implemented but still needs a live-device
  test (tracked in TODO.md).

## Redistribution note

The binary embeds `scripts/ARTIFACTS/lr_din_phase1.syx` (the write-base reference,
FAMC-derived). Per [LICENSE](../LICENSE), FAMC material is included as reference
data only — fine for these free GitHub releases (LICENSE is bundled in every
archive), but do not sell binaries containing it without resolving its status.
