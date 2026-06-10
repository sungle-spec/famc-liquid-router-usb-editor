#!/usr/bin/env python3
"""
Map the remaining v6 fields (trims, amps, gains-units, loop-groups, nick) by:
  1. writing DISTINCTIVE known values to scratch preset 256 over DIN MIDI,
  2. pulling a fresh v6 dump,
  3. diffing preset-256's v6 record against the all-default baseline.

Every changed byte is attributable to one edit, so the field offsets fall out.

Requires the WRITE cable: USB-MIDI interface MIDI OUT -> Router MIDI IN.

  python scripts/lr_v6_remap.py write     # send test values to preset 256
  python scripts/lr_v6_remap.py diff      # pull v6, diff vs baseline
  python scripts/lr_v6_remap.py restore   # put preset 256 back to empty
"""
import sys, time, importlib.util
sys.path.insert(0, 'scripts')
spec = importlib.util.spec_from_file_location('app', 'app.py')
app = importlib.util.module_from_spec(spec)
try: spec.loader.exec_module(app)
except SystemExit: pass
from phase2_bracket import scan_presets
import lr_v6

DIN = 'scripts/ARTIFACTS/lr_din_phase1.syx'
BASE_V6 = 'scripts/ARTIFACTS/lr_v6_phase1.bin'
SCRATCH = 255  # preset index 255 == device "#256"

TEST = {
    'name_nick': 'NICKTEST',
    'trim':  [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
    'amps':  [2, 1, 2, 1],
    'gains': [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 5, 15, 25, 35],
    'loop_g1': [{'loop': 7, 'init': 'on'}, {'loop': 3, 'init': 'off'}] + [{'loop': 0, 'init': 'on'}] * 14,
    'mode': 'loop',
}


def orig_packet():
    return scan_presets(open(DIN, 'rb').read())[SCRATCH]


def send_packet(pkt):
    import rtmidi
    mo = rtmidi.MidiOut(); mo.open_port(0)
    mo.send_message(list(pkt))
    time.sleep(0.3)
    mo.close_port()


def cmd_write():
    pkt = app.splice_preset(orig_packet(), TEST)
    print(f'Sending test values to preset {SCRATCH+1} ({len(pkt)} bytes) over DIN MIDI...')
    send_packet(pkt)
    print('Sent. On the device, navigate away from and back to preset 256 to commit the display,')
    print('then run:  python scripts/lr_v6_remap.py diff')


def cmd_restore():
    print(f'Restoring preset {SCRATCH+1} to original (empty) over DIN MIDI...')
    send_packet(orig_packet())
    print('Restored.')


def cmd_diff():
    import subprocess
    subprocess.run(['.venv/bin/python', 'scripts/lr_usb.py', '--save', 'scripts/ARTIFACTS/lr_v6_remap.bin'],
                   capture_output=True)
    base = lr_v6.split_records(open(BASE_V6, 'rb').read())[SCRATCH]
    new = lr_v6.split_records(open('scripts/ARTIFACTS/lr_v6_remap.bin', 'rb').read())[SCRATCH]
    print(f'Diff of preset {SCRATCH+1} v6 record (offset: base -> new):')
    runs = []
    for o in range(len(new)):
        b = base[o] if o < len(base) else 0
        if b != new[o]:
            runs.append((o, b, new[o]))
    # group contiguous changed offsets
    print(f'{len(runs)} changed bytes:')
    for o, b, n in runs:
        ch = chr(n) if 32 <= n < 127 else '.'
        print(f'  off {o:3d}: {b:#04x} -> {n:#04x} ({n:3d}) {ch}')


if __name__ == '__main__':
    {'write': cmd_write, 'diff': cmd_diff, 'restore': cmd_restore}.get(
        sys.argv[1] if len(sys.argv) > 1 else 'diff', cmd_diff)()
