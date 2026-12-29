# USB-Direct on macOS — SOLVED (2026-06-09)

> **Status: read and write over USB are working.** The Liquid Router can be read
> and written over a single USB-B cable from a modern Apple-Silicon Mac (macOS
> Tahoe 26.x), with **no kext, no DriverKit extension, and no Apple Developer
> account.** This document is the source of truth. Earlier exploration notes
> (`USB_ON_MAC_PLAN.md`, `USB_ON_MAC_INVESTIGATION.md`, `USB_EXECUTION.md`) lived
> in the research phase and are not in this repo; they contained assumptions that
> turned out wrong (notably the 31250 baud and "device ignores serial" conclusions).

## TL;DR

1. **Rewrite the device's FTDI EEPROM product ID** from FAMC's custom value to the
   standard FT-X PID `0x6015`. Apple's in-box FTDI driver then exposes it as a
   normal serial port `/dev/cu.usbserial-<SN>`. Fully reversible.
2. Talk to that port at **230400 baud, 8N1, DTR+RTS asserted**.
3. Send the **connection handshake** `F0 00 00 7A 0F 0F C9 00 00 00 00 F7` (device
   enters *Editor Mode*), then the **get-commands**, and it streams its full preset
   memory back.

`scripts/lr_usb.py` does all of this and parses the preset list.

## Why the old plan failed

The earlier investigation assumed the USB link ran at **31250 baud** (MIDI rate) and
concluded the device "ignores serial" because every probe returned 0 bytes. Both
were wrong:

- The FTDI↔MCU UART runs at **230400 baud**. 31250 is only the *DIN MIDI* rate and
  is unrelated to the USB link. At the wrong baud the device never understands the
  request, so it never replies — and a silent device returns *zero* bytes, not
  garbage, which is exactly what we saw.
- The protocol is **raw framed serial**, not MIDI. Inner bytes can exceed `0x7F`
  (e.g. `0xC9`), so it is *not* valid MIDI sysex despite the `F0…F7` framing.

We also wrongly assumed FAMC's editor used MIDI/CoreMIDI (from an old 2013 Java jar).
The current Mac **LF+ Editor is a Xojo app that talks plain serial** — its CoreMIDI
use is only for syncing to *external* gear (Axe-FX, etc.).

## Step 1 — Native serial port via the EEPROM PID trick

FAMC's Mac driver (`FAMCusbSerialDriver.kext`, a rebranded `FTDIUSBSerialDriver`)
only ever created a `/dev/cu.usbserial` port for FAMC's custom PIDs. It's a **kext**,
so it will not load on Apple-Silicon / modern macOS. The modern equivalent: change
the device's USB PID to a standard FTDI value so Apple's **in-box** DriverKit FTDI
driver claims it.

FAMC custom PIDs (VID `0x0403`):

| Product | PID |
|---|---|
| Liquid Foot+ / +G2 | `0x87C0` |
| **Liquid Router** | **`0x87C1`** |
| X-Series | `0x87C2` |
| G3 / G4 / G5 / G6 | `0x87C3`–`0x87C6` |

Rewrite (one-time, reversible — **back up first**):

```python
from pyftdi.ftdi import Ftdi
from pyftdi.eeprom import FtdiEeprom
for pid in range(0x87C0, 0x87D0):
    try: Ftdi.add_custom_product(0x0403, pid)
    except ValueError: pass
e = FtdiEeprom(); e.open('ftdi://0x0403:0x87c1/1')      # Router; Foot = 0x87c0
open('eeprom_backup.bin', 'wb').write(bytes(e.data))     # BACK UP
e.set_property('product_id', 0x6015)                     # FT-X standard PID
e.commit(dry_run=False)
e.close()
```

Unplug/replug the USB cable. The device now appears as `/dev/cu.usbserial-<SN>`
(`<SN>` = the unit's FTDI serial number). Backups live at
`scripts/ARTIFACTS/eeprom_backup_87c1.bin` (Router) and `eeprom_backup_LF_87c0.bin`
(Foot).

**To revert** (so FAMC's original Windows editor recognizes the device again): same
code with `set_property('product_id', 0x87C1)` (or restore the backup bytes).

## Step 2 — The serial protocol

```
port  : /dev/cu.usbserial-<SN>
baud  : 230400, 8 data bits, no parity, 1 stop bit
lines : DTR asserted, RTS asserted
frame : F0 00 00 <MODEL> <DIR> .. <CMD> .. F7      (raw bytes; NOT MIDI — data may be > 0x7F)
```

- **MODEL** (byte[3]): Liquid Router `0x7A`, Liquid Foot+ `0x7C`.
- **DIR** (byte[1]): `0x00` = host→device, `0x05` = device→host.

| Purpose | Bytes (Router) |
|---|---|
| Connection handshake (enters Editor Mode) | `F0 00 00 7A 0F 0F C9 00 00 00 00 F7` |
| Get-command (data type) | `F0 00 00 7A 0F 0F <X> F7` |
| Write (host→device) | `F0 00 00 7A 00 <type> 01 …F7` |

**USB read commands (`<X>`), mapped 2026-06-10 by probing each individually:**

| `<X>` | Returns | Format |
|---|---|---|
| `0x05` | the **256 presets** | 250-byte v6 records (`scripts/lr_v6.py`) |
| `0x08` | the **30 loop definitions** | 60-byte **raw-ASCII** records (not nibble): name `0x00:0x0E`, nick `0x0E:0x16`, **spill** `0x16` (0/1, probe-confirmed), send-ch `0x17`, return-ch `0x18` (0-indexed), assigned-flag `0x19` |
| `0x0B` | **global block** (ties + device settings + names) | 751 bytes; the 4 unbuffered-wiring ties pack into byte `0x70` — **hi nibble = DIN tie byte-B, lo nibble = byte-C** (same bit decode) |

Both are read **live** at connect (`usb_pull_aux` → `decode_usb_loopdefs` / `decode_usb_ties`)
and overlaid onto the DIN write-base, so the loop-def and tie panels reflect the device, not
the capture-time reference. Verified by full write→live-read→restore round-trip on loop #30.

**Global block layout (cmd `0x0B`), mapped 2026-06-12 by static analysis.** The block's bytes
are the nibble-decoded payload of the DIN cmd=`0E` global record at file offset `0x02C780`
(verified: 4/249 byte diffs, all runtime counters) — so decoded offset `X` ↔ DIN (hi,lo)
nibble pair at `0x02C780 + 0x0B + 2X`, the same mapping the ties use (`0x70` →
`0x02C86B/6C`). Known offsets, anchored against the official manual's Global Menu:

| Decoded offset | Meaning | This device |
|---|---|---|
| `0x06` | **Sysex ID** (factory default 122) | `0x7A` = 122 ✓ anchor |
| `0x69` | **MIDI channel**, stored 0-indexed | `0x0E` → channel 15 |
| `0x6A–0x6F` | Sync ID / Net End / Allow MIDI CMDS / MIDI THRU candidates (`0x6D`=0 matches THRU NO) | `01 01 01 00 0A 01` — unprobed |
| `0x70` | wiring ties (above) | `0x24` |
| `0x71–0x80` | per-channel gain CC# candidates (bit7 = enabled, CC 1–16 default) | `0x81…0x90` — unprobed |
| `0xF9+` / `0x1F4+` | Return / Send channel names | "In - 01"… / "Out - 01"… |

The MIDI channel is editable in the editor (Settings → Global Device Settings) via the same
cmd=`0E` record write the ties use. `scripts/probe_global.py` confirms offsets against
hardware (pull `0x0B`, change one Global-menu setting on the front panel, pull again, diff)
— run it before promoting any of the *unprobed* candidates to a write UI.

(`CA`/`0D`/`0F` returned nothing alone here — they may need the full editor sequence.)

**Write types** (`F0 00 00 7A 00 <type> 01 …F7`): `0A` = preset (512B), `0C` = loop-def
(132B), `0E` = global/ties record (512B). Each is the device's nibble-encoded format and
is written verbatim from a DIN reference dump with edits spliced in; device ACKs `F0 09 F7`.

On handshake the device replies `F0 05 00 7A …F7` and the front panel shows
**"Editor Mode [sel] to exit"**. After the get-commands it streams all presets in
62-byte FTDI read packets (62 data + 2 status per 64-byte USB frame).

### Writing (SOLVED 2026-06-10)

The write packet is **transport-agnostic**: the device accepts its own **512-byte preset
packet** — `F0 00 00 7A 00 0A 01 00 <sub> 0F 0A …F7`, exactly what the old DIN MIDI editor
sent — **over the USB serial link**, provided you first send the C9 handshake (Editor Mode)
at 230400 baud. The device **ACKs each write with `F0 09 F7`**.

```
1. open @230400, DTR+RTS,  send  F0 00 00 7A 0F 0F C9 00 00 00 00 F7   (handshake)
2. send the 512-byte preset packet  F0 00 00 7A 00 0A 01 00 <sub> 0F 0A … F7
3. device replies  F0 09 F7  (ACK)
```

An earlier "USB write doesn't work" conclusion was wrong — it used the 31250 MIDI baud and
skipped the handshake. Build the packet with `splice_preset()` (start from the preset's real
512-byte bytes, splice edits in place — never reconstruct from decoded fields). Proven by
`scripts/lr_usb_write.py` (identity / name / single-field / restore, all read-back-verified)
and wired into the editor's `tx()`. Loop *groups* **are** written from the editor
(even byte = `(init<<7)|loop_ref` at `0x7A` / `0x9A`). An earlier overlap with the
gain region was a wrong offset (`0xB8`); gains live at `0xB9`.

**Note on framing:** because data bytes can be `0xF7`, records are **length-based**,
not `F7`-delimited. A v6 dump is a ~41-byte header (the F0..F7 handshake/status
messages) followed by **256 fixed 250-byte preset records**.

### v6 preset record map (250 bytes each)

Reverse-engineered 2026-06-09 by cross-referencing a v6 dump against a DIN dump of
the same device state (`scripts/lr_v6.py` decodes it; validated 256/256 vs DIN):

| Field | Offset (in record) | Encoding | Status |
|---|---|---|---|
| name | 0–13 | 14 ASCII chars, space-padded | ✅ validated 256/256 |
| nick | 14–21 | 8 ASCII chars (default `Pre -NNN`) | ✅ validated 256/256 |
| mode | 22 | `0/1/2/3` = loop/route/fade/hard | ✅ validated 256/256 |
| routing | 23–54 | 32-byte bitmap: input *i* row at `23+(i-1)*2`, output *j* = bit `(j-1)` | ✅ validated 256/256 |
| gains | 87–102 | 16 bytes, direct 0–127 (default 0x7F) | ✅ confirmed (ch7=104) |
| trims | 121–136 | 16 bytes, direct (ch1–2 unused on the A-16; trim applies ch3–16) | ✅ confirmed (ch3=10) |
| amps | 155 | hi nibble = Force-ON bitmap, lo nibble = Force-OFF bitmap, bit (amp-1) | ✅ validated (on/off/on/off = 0x5a) |
| loop group 1 | 55–70 | 16 slots × 1 byte: `(init<<7) \| loop_ref` (0=empty, 1–30=Loop #NNN) | ✅ validated (Loop#005 on=0x85/off=0x05) |
| loop group 2 | 71–86 | 16 slots × 1 byte, same encoding | ✅ validated |

### Write-only DIN-packet encoder fixes (RE'd 2026-06-10 via USB write→v6 read-back)

The 512-byte DIN write packet (built by `splice_preset`) had two wrong field offsets
inherited from the cloned MIDI editor; both fixed and hardware-verified:

| Field | DIN write location | Encoding |
|---|---|---|
| gains | `0xB9`+i*2 (was `0xB8` + lo-hi order — both wrong) | **(hi,lo)** nibble pair, 0–127; ch1 hi byte = loop-g2 slot-16's ignored odd byte |
| loop g1 / g2 | `0x7A` / `0x9A`, 2 bytes/slot | **even byte = the v6 loop byte** `(init<<7)\|loop_ref`; odd byte ignored by the device |
| amps | on-map `0x141`, off-map `0x142` (was per-amp `encode_hilo` at `0x140`) | bit (amp-1); v6 byte155 = `(0x141&0xF)<<4 \| (0x142&0xF)` |
| loop-def channel | send `0x39/0x3A`, return `0x3B/0x3C` (hi,lo); was a single byte at `0x3C` = return-lo only | both written (A-16 links send==return) |

All RE'd by single-byte DIN probes (`set DIN[X]=0x0F`/`0x00`) over USB, reading the data
back (v6 for presets, cmd `0x08` for loop-defs) and watching which byte/nibble moved.

The v6 format is *cleaner* than DIN (plain bytes, no nibble packing) — notably its
gains are **more reliable** than DIN's (the editor's DIN gain decoder has a
mode-byte-sharing bug; v6 stores the true value). Reference matched pairs committed:
`lr_v6_phase1.bin`/`lr_din_phase1.syx` (default state) and
`lr_v6_tg.bin`/`lr_din_tg.syx` (with distinctive trim/gain/amp values on preset 256).

## How the protocol was captured

SIP blocks dtrace on this Mac, so the live LF+ Editor↔device serial traffic was
captured with a **DYLD function interposer**. The editor is Developer-ID signed but
has `flags=0x0` (no hardened runtime / no library validation), so
`DYLD_INSERT_LIBRARIES` injection works with no sudo and no SIP changes.

- `scripts/lf_interpose.c` — hooks `read`/`write` (filtered to the usbserial fd) and
  `ioctl`, hex-logging both directions. Build (must be **x86_64** for the Rosetta
  process): `clang -arch x86_64 -dynamiclib -O2 -o scripts/ARTIFACTS/lf_interpose.dylib scripts/lf_interpose.c`
- Inject into a de-quarantined copy of the editor:
  `DYLD_INSERT_LIBRARIES=.../lf_interpose.dylib "<app>/Contents/MacOS/LF+ Editor"`
- Capture: `scripts/ARTIFACTS/lf_protocol_capture.txt` (the interposer itself
  writes `/tmp/lf_dyld_capture.txt`; the committed copy was renamed).

## Scripts

| Script | Purpose |
|---|---|
| `scripts/lr_usb.py` | **USB-Direct read transport** — handshake → dump → parse preset list. Validated: 255/256 presets. |
| `scripts/famc_handshake.py` | Replay the reverse-engineered handshake against either device (`lf`/`lr`). |
| `scripts/lf_interpose.c` | DYLD interposer used to capture the live protocol. |
| `scripts/phase0_*.py`, `vcp_listen.py`, `lf_probe.py`, `phase2_usb_write.py` | Exploration/diagnostic scripts (historical). |

Prereqs: `pyftdi`, `pyusb`, `pyserial` (in `requirements.txt`); `libusb` via Homebrew
(only needed for EEPROM access at the custom PID — once at `0x6015` the in-box driver
handles the serial port and plain `pyserial` is enough).

## Status & next steps

- [x] Native serial port (EEPROM trick) — both devices
- [x] Connection handshake + baud (230400) reverse-engineered and proven
- [x] Full preset read over USB; **v6 parser complete** — name, nick, mode, routing,
      trims, gains, **amps, loop-groups** all decoded and validated (`scripts/lr_v6.py`)
- [x] LF+ Editor confirmed running natively on Apple Silicon via the same trick
- [x] **`app.py` is a one-cable USB read/write editor** (port 5005) — no DIN, no MIDI
      interface. Connect → handshake → pull v6 → edit → Send (device ACKs `f0 09 f7`)
- [x] **Write path proven + wired**, with all three DIN-packet encoder bugs fixed
      (gains `0xB9` hi-lo, loop byte = v6 `(init<<7)|loop_ref`, amps bitmaps `0x141`/`0x142`).
      Every per-preset field writes correctly and surgically.
- [x] **Loop-def writes verified** (name + send/return channel) — read back over USB via
      cmd `0x08`. Fixed the channel offsets (send `0x39/0x3A`, return `0x3B/0x3C` hi-lo;
      old code wrote only `0x3C`).
- [x] **Global-tie writes verified** — land + reflected in cmd `0x0B` byte `0x70`.
- [x] **Restore .syx** (formerly Sync-All) writes every record from a **user-loaded**
      backup on one handshake. It stays disabled after a plain Connect, because Connect
      loads the bundled write-base reference rather than a dump of the attached device.
- [x] **Live loop-defs/ties wired in (2026-06-10)** — connect now reads cmd `0x08`/`0x0B`
      and overlays them onto the DIN write-base, so both panels reflect the device. Spill
      byte (`0x16`) and the tie nibble-packing in byte `0x70` mapped against the reference;
      full write→live-read→restore round-trip verified on loop #30.
- [x] **Housekeeping:** old repo (`famc-liquid-router-a16-editor`) given an archive note on
      `main` + `usb-midi` pointing here as the canonical USB editor (branch kept, not deleted).
