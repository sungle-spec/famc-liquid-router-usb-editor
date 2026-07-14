#!/usr/bin/env python3
"""
Phase 2 (USB write) — send a single preset write over the native VCP port and
verify by eye on the device LCD (we can't read back over USB).

Uses a REAL preset packet from a saved DIN dump (so the packet is known-good),
splices in a recognisable name, and writes it to /dev/cu.usbserial. Target
defaults to preset 255 ('Preset #256', an unused placeholder). Restorable:
pass --restore to write the original packet back.

Usage:
    python scripts/phase2_usb_write.py                 # write 'USBWRITE' to preset 255
    python scripts/phase2_usb_write.py --name HELLO --preset 255
    python scripts/phase2_usb_write.py --restore       # put the original name back

NOTE: historical research script (superseded by app.py's write path). It imports
helpers from a phase2_bracket module that was never committed, so it documents
the experiment rather than running out of the box.
"""
import sys, time, glob, argparse
sys.path.insert(0, 'scripts')
import serial
from phase2_bracket import scan_presets, splice_name, decode_hilo_string, NAME_FULL_OFF, NAME_FULL_LEN

DUMP = 'scripts/ARTIFACTS/lr_din_phase1.syx'
BAUD = 31250


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--preset', type=int, default=255)
    ap.add_argument('--name', default='USBWRITE')
    ap.add_argument('--restore', action='store_true', help='write the original packet back')
    ap.add_argument('--chunked', action='store_true', help='send in 32-byte chunks with 10ms gaps (MIDI-like pacing)')
    args = ap.parse_args()

    port = (glob.glob('/dev/cu.usbserial-*') or [None])[0]
    if not port:
        print('No /dev/cu.usbserial-* (device at 0x6015 + replugged?)'); sys.exit(2)

    presets = scan_presets(open(DUMP, 'rb').read())
    if args.preset not in presets:
        print(f'preset {args.preset} not in dump'); sys.exit(1)
    original = presets[args.preset]
    orig_name = decode_hilo_string(original, NAME_FULL_OFF, NAME_FULL_LEN)

    if args.restore:
        packet = original
        what = f'RESTORE original name {orig_name!r}'
    else:
        packet = splice_name(original, args.name)
        what = f'WRITE name {args.name!r} (was {orig_name!r})'

    print(f'Port    : {port} @ {BAUD} baud')
    print(f'Target  : preset {args.preset} (device shows #{args.preset+1})')
    print(f'Action  : {what}')
    print(f'Packet  : {len(packet)} bytes, {packet[:8].hex()}...{packet[-4:].hex()}')

    ser = serial.Serial(port, BAUD, timeout=0.3)
    ser.dtr = True
    ser.rts = True
    time.sleep(0.2)
    ser.reset_input_buffer()

    if args.chunked:
        for i in range(0, len(packet), 32):
            ser.write(packet[i:i+32]); ser.flush(); time.sleep(0.01)
    else:
        ser.write(packet); ser.flush()
    time.sleep(0.3)
    # opportunistic: see if device says anything back (it shouldn't, but capture if so)
    echo = ser.read(ser.in_waiting or 0)
    ser.close()

    print(f'Sent OK.{" Device echoed " + str(len(echo)) + " bytes: " + echo[:16].hex() if echo else " (no echo, expected)"}')
    print()
    print(f'>>> On the device: navigate to preset #{args.preset+1} and read the LCD name.')
    print(f"    If it shows {('the original ' + repr(orig_name)) if args.restore else repr(args.name[:14])}, the USB WRITE path works.")


if __name__ == '__main__':
    main()
