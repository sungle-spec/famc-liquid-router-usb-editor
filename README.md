# FAMC Liquid Router A-16 — USB Direct Editor

A browser-based editor for the [FAMC Liquid Router A-16](https://www.famcmusic.com/)
that talks to the device over a **single USB-B cable**, natively on **Apple Silicon
macOS** — no MIDI interface, no DIN cabling, no kext, no DriverKit extension, no
Apple Developer account.

FAMC went out of business and never released a working editor for modern macOS. This
project reverse-engineered the device's USB protocol and rebuilt the editor around it.

> **Companion project:** the original MIDI/DIN editor lives at
> [famc-liquid-router-a16-editor](https://github.com/sungle-spec/famc-liquid-router-a16-editor).
> This repo is the USB-direct variant and the home of the USB reverse-engineering work.

> 📖 **New here? Read the [User Guide](USER_GUIDE.md)** — concepts, first-time USB setup, a UI
> tour, worked rig examples and troubleshooting, starting from zero.

## Status

| Phase | State |
|---|---|
| EEPROM PID trick → native serial port | ✅ done |
| USB protocol reverse-engineered (230400 baud) | ✅ done |
| Read editor (connect, pull, render presets) | ✅ working |
| v6 fields: name, nick, mode, routing, trims, gains, amps, loop-groups | ✅ all decoded |
| **Write path — save presets over USB** | ✅ working ([Send to LR]) |
| Global device settings (MIDI channel) | ✅ editable (offset confirmation probe: `scripts/probe_global.py`) |

**Read *and* write over one USB cable.** Edits to a preset's name, routing, mode, trims,
gains, amp switches and **loop sequences** are sent back to the device (it ACKs each write),
each one surgical — only the fields you changed. The write packet is the
device's own 512-byte preset packet — identical to what the old DIN editor sent, just over
the USB serial link after the handshake.

## How it works (the short version)

1. **EEPROM PID trick.** FAMC's Mac driver was an FTDI VCP **kext** that won't load on
   Apple Silicon. Rewriting the device's FTDI EEPROM product ID from FAMC's custom
   `0x87C1` to the standard FT-X `0x6015` makes **Apple's in-box driver** expose it as
   `/dev/cu.usbserial-…`. Reversible; EEPROM backed up.
2. **The protocol.** The device speaks a raw framed-serial protocol at **230400 baud**
   (not the 31250 MIDI rate). A handshake puts it into Editor Mode; get-commands stream
   all 256 presets back as fixed 250-byte records, the 30 loop definitions (cmd `0x08`,
   60-byte records), and a global block carrying the wiring ties and device settings —
   MIDI channel, Sysex ID (cmd `0x0B`).
3. **The editor.** `app.py` is a Flask app: connect → handshake → pull dump → decode →
   render → edit → **send back** (the device ACKs `f0 09 f7`). The write base is a real
   DIN dump of this device (`scripts/ARTIFACTS/lr_din_phase1.syx`) with live preset state
   overlaid. Full protocol + field map in **[USB_DIRECT_MAC.md](USB_DIRECT_MAC.md)**.

## One-time device setup (EEPROM PID)

The Router must be at the standard FTDI PID so macOS's built-in driver claims it:

```bash
brew install libusb
python3 -m pip install pyftdi pyusb
```
```python
from pyftdi.ftdi import Ftdi
from pyftdi.eeprom import FtdiEeprom
for pid in range(0x87C0, 0x87C7):
    try: Ftdi.add_custom_product(0x0403, pid)
    except ValueError: pass
e = FtdiEeprom(); e.open('ftdi://0x0403:0x87c1/1')      # Router
open('scripts/ARTIFACTS/eeprom_backup_87c1.bin','wb').write(bytes(e.data))  # BACK UP
e.set_property('product_id', 0x6015); e.commit(dry_run=False); e.close()
```
Unplug/replug the USB-B cable → the Router appears as `/dev/cu.usbserial-LRXMUURQ`.
(Backups are committed under `scripts/ARTIFACTS/`. To revert, write `0x87C1` back.)

## Run the editor

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py           # serves on http://localhost:5005
```

Then in the browser: click **Connect** — the device switches to "Editor Mode" and the
editor fills with your live presets. Edit a preset's name, routing, mode, trims, gains or
amp switches and click **Send to LR** to write it back over USB. If a connect returns
nothing, press **[sel]** on the device to return to its normal preset screen and retry.

The 256 presets list down a **vertical rail** on the left with a **type-to-filter** box (number /
name / nick) and **keyboard shortcuts** (↑/↓ or `[`/`]` to step presets, `/` to search, ⌘/Ctrl+S
to save JSON, ⌘/Ctrl+Enter to Send). **Reset Preset** stages the current preset back to factory
defaults for review before you Send. In the **Loops** panel a **Live ⇄ Capture-time** toggle flips
the loop-definition and wiring-tie display between the live device read and the bundled reference.

**Global device settings:** the Settings panel's *Global Device Settings* card edits the router's
**MIDI channel** (1–16) — the channel it listens on for all DIN MIDI control (preset PC#s, loop
on/off CC#71–100, amp/gain/trim CCs). Like the wiring ties, it writes to the device the moment you
change it. The full MIDI command chart is in the
[User Guide's MIDI Implementation appendix](USER_GUIDE.md#appendix-midi-implementation), and a
complete worked rig (guitar in, 14 MIDI-switchable pedal loops, one output) is in
**[docs/RIG_SETUP.md](docs/RIG_SETUP.md)**.

### EEPROM setup helper

Instead of the raw snippet above, a guided, idempotent wizard does the PID change with
auto-backup + read-back verification and a revert path (dry-run by default):

```bash
python scripts/eeprom_setup.py status            # show current PID
python scripts/eeprom_setup.py setup --write     # back up + verify, then write 0x6015
python scripts/eeprom_setup.py revert --from scripts/ARTIFACTS/eeprom_backup_87c1.bin --write
```

## Security & offline

The editor is an **unauthenticated local tool that writes to your hardware**, so it binds
**`127.0.0.1` only** (override with `FAMC_HOST=0.0.0.0` if you really mean to). Socket.IO CORS is
restricted to the local origins, every state-changing request needs a per-session **CSRF token**
+ a local-origin check, and `/api/send_raw` is disabled unless you launch with `--debug`. The
Socket.IO client is **vendored** (served from `/vendor/`), so the app works fully **offline** next
to a rack. `app_patches`-style verification: `bash` the reviewer's `verify_security.sh`.

## Cross-platform & packaging

Port discovery covers macOS (`/dev/cu.usbserial-*`), Linux (`/dev/ttyUSB*`) and Windows (FTDI VID
via `pyserial`). Protocol round-trip tests: `pip install -r requirements-dev.txt && pytest tests/`.

### Desktop builds (mac / Linux / Windows)

Standalone no-terminal apps — **the exact same editor**: the binary starts the local server and
auto-opens your browser, identical to `python app.py`. Built by GitHub Actions
(`.github/workflows/build.yml`): run the *Build desktop apps* workflow for artifacts, or push a
`v*` tag to publish a GitHub Release with all three archives (`.app` zip for macOS arm64, `tar.gz`
for Linux, folder zip for Windows). Local builds: `pyinstaller packaging/famc_editor.spec` (builds
only the OS you're on). Binaries are **unsigned** — macOS: right-click → Open the first time;
Windows: SmartScreen → "More info" → "Run anyway". Full build/signing/per-OS notes:
**[docs/BUILDING.md](docs/BUILDING.md)**.

## Layout

| Path | What |
|---|---|
| `app.py` | the USB Direct editor (Flask, port 5005, self-contained) |
| `USER_GUIDE.md` | **comprehensive illustrated user manual** — concepts, setup, UI tour, worked examples with screenshots, troubleshooting, MIDI chart |
| `docs/img/` + `scripts/gen_screenshots.py` | the guide's screenshots and the script that regenerates them from the live UI |
| `USB_DIRECT_MAC.md` | full protocol spec + EEPROM trick + v6 field map |
| `docs/RIG_SETUP.md` | worked rig recipe: guitar in, 14 MIDI-switchable pedal loops, output + full MIDI CC chart |
| `LICENSE` | MIT (our work) + third-party/hardware-risk notice |
| `tests/` | protocol round-trip unit tests (`pytest`) |
| `packaging/` | PyInstaller spec for the standalone desktop apps |
| `docs/BUILDING.md` | desktop-build guide: CI artifacts/releases, local builds, signing, per-OS notes |
| `.github/workflows/build.yml` | CI matrix building the mac/Linux/Windows apps |
| `scripts/eeprom_setup.py` | guided, idempotent EEPROM PID wizard (backup/verify/revert) |
| `vendor/` | bundled Socket.IO client (offline) |
| `docs/a16-review/` | archived security/UX review + patches (implemented — see its `STATUS.md`) |
| `FORUM_POST.md` | shareable write-up: running the LF+ Editor natively on Apple Silicon |
| `TODO.md` | detailed next-steps |
| `scripts/` | the reverse-engineering + diagnostic tools (`lr_v6.py`, `lr_usb.py`, `lf_interpose.c`, `capture_din.py`, …) |
| `scripts/ARTIFACTS/` | reference data: EEPROM backups, matched v6/DIN dump pairs, protocol capture |

## Safety notes

- **Writes** are *surgical* — only the fields you actually changed go to the preset you
  Send (the packet's header carries the target index). Start from a scratch preset if
  experimenting; full DIN + v6 backups live in `scripts/ARTIFACTS/`. **Sync All to LR** is
  destructive — it rewrites every preset.
- Global ties and loop *definitions* are read **live** from the device (get-commands
  `0x08` and `0x0B`, separate from the v6 preset stream) and write back through the same
  packet path — both round-trip-verified on hardware.
- The EEPROM change is reversible and backed up — but **interrupting the EEPROM write can
  disable the device's USB interface.** Use `scripts/eeprom_setup.py` (auto-backup + verify).
- **Use at your own risk — no warranty.** This tool overwrites presets and rewrites an EEPROM;
  see [LICENSE](LICENSE) for the full disclaimer and the third-party-artifact note (FAMC firmware
  and the captured reference dumps are reference-only, not for redistribution in a paid product).
- Tested on macOS Tahoe (Apple Silicon), Router firmware v1.89.
