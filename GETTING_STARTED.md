# Getting Started

Launch the FAMC Liquid Router A-16 editor in your browser in about two minutes.
No hardware needed for the first run — the editor starts in offline mode with a
bundled reference dump, so you can explore everything before you ever plug in.

## 1. Prerequisites

- **Python 3.11 or newer** — check with `python3 --version` (3.9 and 3.10 are end-of-life)
- **git** (or download the repo as a ZIP from GitHub)

## 2. Launch the editor (all platforms)

```bash
git clone https://github.com/sungle-spec/famc-liquid-router-usb-editor.git
cd famc-liquid-router-usb-editor
./run.sh
```

`run.sh` creates a virtualenv, installs the packages in `requirements.txt`, and
starts the editor at **http://localhost:5005** (your browser opens automatically).
On Windows, run the equivalent by hand:

```
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python app.py
```

That's it — the editor is now running **offline** with the bundled reference
dump: 256 presets, loop definitions and wiring ties, fully browsable and
editable. Nothing touches hardware until you click **Connect** and then
**Send to LR**. The server binds to localhost only and works with no internet
connection.

> New to the Router's concepts (loops, groups, slots, spill)? Start with the
> **[User Guide §1](USER_GUIDE.md#1-concepts)** — then come back here to connect.

## 3. Connect your Router

One-time setup differs per OS. After it's done, connecting is always the same:
plug in the USB-B cable, make sure the Router is on its normal preset screen,
and click **🔌 Connect** in the toolbar.

### macOS

FAMC's original Mac driver is a kernel extension that won't load on Apple
Silicon or modern macOS. The fix is a **one-time, reversible** change of the
Router's FTDI Product ID so Apple's built-in driver exposes it as a serial
port. Use the guided wizard — it backs up the EEPROM and verifies every step
(dry-run by default; nothing is written without `--write`):

```bash
brew install libusb
.venv/bin/pip install pyftdi pyusb
python scripts/eeprom_setup.py status            # show the current PID
python scripts/eeprom_setup.py setup --write     # back up, verify, write 0x6015
```

Unplug/replug the cable — the Router appears as `/dev/cu.usbserial-XXXXXXXX`
and the editor finds it automatically. To undo the change later:

```bash
python scripts/eeprom_setup.py revert --from scripts/ARTIFACTS/<your-backup>.bin --write
```

Background and the manual (non-wizard) route: **[USB_DIRECT_MAC.md](USB_DIRECT_MAC.md)**.

### Windows

**Install the FAMC drivers first** — they're packaged with the original FAMC
editor download. They bind the Router's USB ID as a COM port, and this editor
then finds it by the FTDI vendor ID; no EEPROM change is needed. (If your
Router has already had the macOS EEPROM step done, Windows' standard FTDI VCP
driver picks it up instead — either state works.)

### Linux

The kernel's `ftdi_sio` driver does the work. Give your user serial permission
once, then log out and back in:

```bash
sudo usermod -a -G dialout $USER
```

If your Router is still at FAMC's factory USB ID (no EEPROM step done), teach
the driver the ID after each boot — or do the one-time EEPROM step above:

```bash
echo 0403 87c1 | sudo tee /sys/bus/usb-serial/drivers/ftdi_sio/new_id
```

> Windows and Linux have not yet been verified against a live Router (macOS
> has, firmware v1.89) — reports welcome.

## 4. First connect

Click **🔌 Connect**. The Router's screen switches to **"Editor Mode"** and the
editor fills with your live presets — read straight off the device, no file to
load. Edit anything, then **⬆ Send to LR** writes just your changes back (the
device acknowledges every write). Press **[sel]** on the Router to leave Editor
Mode when you're done.

If the connect returns nothing, press **[sel]** on the device so it shows its
normal preset screen and try again — more help in
**[User Guide §11 Troubleshooting](USER_GUIDE.md#11-troubleshooting)**.

## Where to next

- **[USER_GUIDE.md](USER_GUIDE.md)** — the full illustrated manual: UI tour,
  worked rig examples, MIDI implementation chart.
- **[docs/RIG_SETUP.md](docs/RIG_SETUP.md)** — a complete worked rig: guitar in,
  14 MIDI-switchable pedal loops, one output.
- **[USB_DIRECT_MAC.md](USB_DIRECT_MAC.md)** — the reverse-engineered USB
  protocol, for the curious.
