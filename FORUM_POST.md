# Running the LF+ Editor natively on Apple Silicon Macs (M1/M2/M3/M4) — no Parallels, no kext

**TL;DR:** FAMC's Mac "driver" was just a rebranded FTDI serial driver, and it's a kernel extension (kext) that **will not load on Apple Silicon / modern macOS**. But the LF+ Editor doesn't actually need *FAMC's* driver — it just needs the controller to show up as a serial port. If you rewrite the FTDI chip's USB Product ID to a standard value, **Apple's own built-in FTDI driver** creates that serial port for you, and the editor connects natively. It's reversible, takes 2 minutes, and needs no Apple Developer account or DriverKit extension.

### Why the old way breaks

FAMC's Mac driver (`FAMCusbSerialDriver.kext`) is a copy of FTDI's old `FTDIUSBSerialDriver` kext, set to match FAMC's *custom* USB Product IDs (the LF+ is `0x87C0`). Apple deprecated and then blocked this style of kext — on Apple Silicon it simply won't load, so the editor reports **"No Communication … Are drivers installed?"** even though everything's plugged in.

The key realization: the LF+ Editor talks to the controller over a plain **serial port**. macOS has had a built-in FTDI driver for years — but it only recognizes FTDI's *standard* Product IDs, not FAMC's custom one. Change the controller's PID to a standard one and the built-in driver takes over.

### The fix (one-time, reversible)

You'll rewrite the FTDI EEPROM Product ID from FAMC's `0x87C0` to the standard FT-X value `0x6015`. **Back up the EEPROM first** (the script below does this automatically).

**1. Install the tools — paste into Terminal:**
```bash
brew install libusb
python3 -m pip install pyftdi pyusb
```

**2. Plug in the Liquid Foot, then paste this whole block into Terminal** (it creates the script and runs it):
```bash
cat > ~/famc_to_serial.py <<'PY'
import os
from pyftdi.ftdi import Ftdi
from pyftdi.eeprom import FtdiEeprom

FAMC_PIDS = list(range(0x87C0, 0x87C7))   # all FAMC products
for pid in FAMC_PIDS:
    try: Ftdi.add_custom_product(0x0403, pid)
    except ValueError: pass

devs = [d for d, _ in Ftdi.list_devices() if d.pid in FAMC_PIDS]
if not devs:
    raise SystemExit("No FAMC device at a custom PID — already converted, or not plugged in.")
d = devs[0]
print(f"Found {d.description}  PID=0x{d.pid:04x}  SN={d.sn}")

e = FtdiEeprom(); e.open(f"ftdi://0x0403:0x{d.pid:04x}/1")
backup = os.path.expanduser(f"~/famc_eeprom_backup_{d.sn}_{d.pid:04x}.bin")
open(backup, "wb").write(bytes(e.data))
print("EEPROM backed up to", backup)            # <-- keep this file!
e.set_property("product_id", 0x6015)
e.commit(dry_run=False)
e.close()
print("Done. PID is now 0x6015. Unplug and replug the USB cable.")
PY
python3 ~/famc_to_serial.py
```

**3. Unplug and replug the USB cable.** The controller now appears to macOS as a standard serial device.

**4. Open the LF+ Editor and flip the CONNECT switch** (top-right of the toolbar). There's nothing to configure — the editor **auto-detects** the controller and connects on its own. The controller's screen should change to **"Editor Mode [sel] to exit."** Done — running natively, no Parallels.

### To undo it

If you ever want FAMC's original driver/Windows flow back, change the PID back. Plug in the controller and paste this into Terminal (it uses `0x87C0` — the LF+ value; use your model's PID from the table below if different):
```bash
cat > ~/famc_revert.py <<'PY'
from pyftdi.ftdi import Ftdi
from pyftdi.eeprom import FtdiEeprom
Ftdi.add_custom_product(0x0403, 0x6015)
e = FtdiEeprom(); e.open("ftdi://0x0403:0x6015/1")
e.set_property("product_id", 0x87C0)   # <-- your model's original PID
e.commit(dry_run=False); e.close()
print("Reverted to 0x87C0. Unplug and replug the USB cable.")
PY
python3 ~/famc_revert.py
```

### Notes / caveats

- **Keep the EEPROM backup file** (saved to your home folder). A bad EEPROM write is recoverable (FTDI chips fall back to defaults), but the backup makes revert trivial.
- Prefer a GUI? On a Windows PC (or Parallels) you can do the same PID change with FTDI's free **FT_Prog** tool — set Product ID to `0x6015`, program, done.
- This is simpler than the DriverKit/system-extension route some have used — no Apple Developer account, no signing/notarizing.
- It works for the **whole FAMC family** (same VID `0x0403`):

  | Model | Custom PID |
  |---|---|
  | Liquid Foot+ / +G2 | `0x87C0` |
  | Liquid Router | `0x87C1` |
  | X-Series | `0x87C2` |
  | G3 / G4 / G5 / G6 | `0x87C3`–`0x87C6` |

- Bonus for tinkerers: once it's a standard serial port, the device is also reachable from your own tools. (The FAMC editor protocol is plain framed serial at **230400 baud** — handy if you want to script dumps/backups.)

Hope this helps someone who's been stuck on a Mac. Credit to the folks who documented the kext/DriverKit dead-ends — this is just a shorter path to the same goal.
