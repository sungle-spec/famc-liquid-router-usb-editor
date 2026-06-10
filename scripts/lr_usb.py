#!/usr/bin/env python3
"""
Liquid Router USB-Direct transport (read path) — reverse-engineered 2026-06-09
from the LF+ Editor's live serial traffic (DYLD-interposer capture).

Protocol (raw framed serial over the native FTDI VCP port):
  port  : /dev/cu.usbserial-LRXMUURQ   (device EEPROM PID set to 0x6015)
  baud  : 230400, 8N1, DTR+RTS asserted
  frame : F0 00 00 <MODEL> <dir> .. <cmd> .. F7   MODEL: Router=0x7A, Foot=0x7C
          dir byte[1]: 00=host->device, 05=device->host
  connect handshake : F0 00 00 7A 0F 0F C9 00 00 00 00 F7   (device enters Editor Mode, replies F0 05 00 7A..)
  get/dump commands  : F0 00 00 7A 0F 0F <X> F7   X in {CA,05,0D,0F}

Usage:
    python scripts/lr_usb.py            # connect, pull dump, list presets
    python scripts/lr_usb.py --save out.bin
"""
import sys, time, glob, re, argparse

MODEL_LR = 0x7A
BAUD = 230400


def msg(model, *body):
    return bytes([0xF0, 0x00, 0x00, model, *body, 0xF7])


HANDSHAKE = msg(MODEL_LR, 0x0F, 0x0F, 0xC9, 0x00, 0x00, 0x00, 0x00)
GET_CMDS = [msg(MODEL_LR, 0x0F, 0x0F, x) for x in (0xCA, 0x05, 0x0D, 0x0F)]


def find_port():
    for p in glob.glob('/dev/cu.usbserial-LRXMUURQ') + glob.glob('/dev/cu.usbserial-*'):
        return p
    return None


def connect_and_dump(port, settle=0.3, idle=1.5, maxwait=8.0):
    import serial
    ser = serial.Serial(port, BAUD, timeout=0.2)
    ser.dtr = True
    ser.rts = True
    time.sleep(settle)
    ser.reset_input_buffer()
    # handshake (enters editor mode) + dump requests
    ser.write(HANDSHAKE); ser.flush(); time.sleep(0.3)
    for c in GET_CMDS:
        ser.write(c); ser.flush(); time.sleep(0.25)
    # read until idle
    buf = bytearray()
    t0 = time.time(); last = t0
    while time.time() - t0 < maxwait:
        n = ser.in_waiting
        chunk = ser.read(n if n else 1)
        if chunk:
            buf.extend(chunk); last = time.time()
        elif buf and time.time() - last > idle:
            break
    ser.close()
    return bytes(buf)


def deframe(buf):
    """Split the stream into F0..F7 messages (best-effort)."""
    msgs = []
    i = 0
    while i < len(buf):
        if buf[i] == 0xF0:
            end = buf.find(0xF7, i + 1)
            if end == -1:
                break
            msgs.append(buf[i:end + 1])
            i = end + 1
        else:
            i += 1
    return msgs


def extract_presets(buf):
    """Preset display strings look like 'NAME...... Pre -NNN'. Return [(num, name)]."""
    out = []
    for m in re.finditer(rb'([ -~]{2,16}?)\s*Pre -(\d{3})', buf):
        name = m.group(1).decode('ascii', 'replace').strip()
        num = int(m.group(2))
        out.append((num, name))
    # dedupe by preset number, keep first
    seen = {}
    for num, name in out:
        seen.setdefault(num, name)
    return sorted(seen.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--save', metavar='FILE')
    args = ap.parse_args()
    port = find_port()
    if not port:
        print('No /dev/cu.usbserial-LRXMUURQ (device at 0x6015 + plugged in?)'); sys.exit(2)
    print(f'Port {port} @ {BAUD} baud — connecting (handshake puts device in Editor Mode)...')
    data = connect_and_dump(port)
    print(f'Received {len(data)} bytes')
    if args.save:
        open(args.save, 'wb').write(data); print(f'Raw dump saved -> {args.save}')
    msgs = deframe(data)
    print(f'De-framed into {len(msgs)} F0..F7 messages')
    presets = extract_presets(data)
    print(f'Parsed {len(presets)} presets:')
    for num, name in presets[:32]:
        print(f'  #{num:03d}  {name!r}')
    if len(presets) > 32:
        print(f'  ... (+{len(presets)-32} more)')


if __name__ == '__main__':
    main()
