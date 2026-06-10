#!/usr/bin/env python3
"""
Front-panel field-mapping helper for step 2 (amps, loops, 0x80 block).

No write cable needed: you change ONE thing on scratch preset 256 using the
device's front panel, and this tool pulls a fresh v6 USB dump and diffs the
preset-256 record against a previous snapshot. Every changed byte is then
attributable to that single edit, so the field offset + encoding fall out.

  python scripts/step2_diff.py snap before          # pull v6, save snapshot 'before'
  ( ...change one amp/loop on the device front panel, save the preset... )
  python scripts/step2_diff.py snap after           # pull v6, save snapshot 'after'
  python scripts/step2_diff.py diff before after 255 # changed bytes in device preset 255

The trailing preset number (device #1..256, default 256) selects which record to
diff/decode. Snapshots are full dumps, so any preset can be compared after the fact.
Snapshots are written to scripts/ARTIFACTS/step2_<label>.bin (raw dumps).
The device must be on its NORMAL preset screen when you snap (press [sel] to
exit Editor Mode / any menu first), or the USB handshake returns 0 bytes.
"""
import sys, os, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.join(HERE, 'ARTIFACTS')
SCRATCH = 255  # default record index 255 == device "#256"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, f'{name}.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def snap(label, idx=SCRATCH):
    lr_usb = _load('lr_usb')
    port = lr_usb.find_port()
    if not port:
        sys.exit('No /dev/cu.usbserial-* — device at 0x6015 and plugged in?')
    print(f'Port {port} @ {lr_usb.BAUD} baud — handshake puts device in Editor Mode...')
    data = lr_usb.connect_and_dump(port)
    print(f'Received {len(data)} bytes')
    if len(data) < 60000:
        sys.exit('Short dump — press [sel] on the device to return to the normal '
                 'preset screen, then snap again.')
    out = os.path.join(ART, f'step2_{label}.bin')
    open(out, 'wb').write(data)
    rec = _record(data, idx)
    print(f'Saved snapshot -> {out}')
    print(f"Preset {idx+1}: name={rec[0:14].decode('ascii','replace').rstrip()!r}")


def _record(data, idx=SCRATCH):
    lr_v6 = _load('lr_v6')
    return lr_v6.split_records(data)[idx]


def diff(a, b, idx=SCRATCH):
    da = open(os.path.join(ART, f'step2_{a}.bin'), 'rb').read()
    db = open(os.path.join(ART, f'step2_{b}.bin'), 'rb').read()
    ra, rb = _record(da, idx), _record(db, idx)
    runs = [(o, ra[o], rb[o]) for o in range(len(rb)) if ra[o] != rb[o]]
    print(f'Diff preset {idx+1}: {a} -> {b}   ({len(runs)} changed bytes)')
    for o, x, y in runs:
        bits_x = format(x, '08b')
        bits_y = format(y, '08b')
        ch = chr(y) if 32 <= y < 127 else '.'
        print(f'  off {o:3d}: {x:#04x} -> {y:#04x}   {bits_x} -> {bits_y}   ({y:3d}) {ch}')
    if not runs:
        print('  (no differences — did the edit save on the device?)')


if __name__ == '__main__':
    args = sys.argv[1:]
    if args and args[0] == 'snap' and len(args) in (2, 3):
        snap(args[1], int(args[2]) - 1 if len(args) == 3 else SCRATCH)
    elif args and args[0] == 'diff' and len(args) in (3, 4):
        diff(args[1], args[2], int(args[3]) - 1 if len(args) == 4 else SCRATCH)
    else:
        print(__doc__)
        sys.exit(2)
