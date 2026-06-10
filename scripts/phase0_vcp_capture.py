#!/usr/bin/env python3
"""
Phase 0d — capture the auto-dump via the native kernel VCP port.

After rewriting the EEPROM PID to 0x6015, the stock AppleUSBFTDI driver
exposes the LR as /dev/cu.usbserial-LRXMUURQ. This opens it with pyserial
(real kernel VCP open -> DTR/RTS asserted the same way the Windows driver
did) and listens for the connect-time auto-dump.

Tries, in order, until F0 00 00 7A appears:
  1. open with DTR asserted, listen
  2. DTR low->high transition, listen
  3. RTS+DTR both asserted, listen

Read-only. Never writes device memory.
"""
import sys, time, glob
from pathlib import Path
import serial

ART = Path(__file__).parent / 'ARTIFACTS'
ART.mkdir(exist_ok=True)
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])
BAUD = 31250


def find_port():
    for p in glob.glob('/dev/cu.usbserial-*') + glob.glob('/dev/cu.usbserial*'):
        return p
    return None


def listen(ser, seconds):
    buf = bytearray()
    t0 = time.time(); last = t0
    while time.time() - t0 < seconds:
        n = ser.in_waiting
        chunk = ser.read(n if n else 1)
        if chunk:
            buf.extend(chunk); last = time.time()
        else:
            if buf and time.time() - last > 2.5:
                break
    return bytes(buf)


def attempt(port, label, setup, seconds=15):
    ser = serial.Serial()
    ser.port = port
    ser.baudrate = BAUD
    ser.timeout = 0.3
    # configure modem lines BEFORE open where pyserial allows
    setup(ser)
    ser.open()
    # also (re)assert after open
    setup(ser)
    data = listen(ser, seconds)
    ser.close()
    ok = HDR in data
    flag = 'HEADER' if ok else ('bytes' if data else '----')
    print(f'  [{flag:>6}] {label:<26} {len(data):>7} bytes  first16={data[:16].hex()}')
    if data:
        (ART / f'vcp_{label}.bin').write_bytes(data)
    return data, ok


def main():
    port = find_port()
    if not port:
        print('No /dev/cu.usbserial-* found. Is the device replugged with PID 0x6015?')
        sys.exit(2)
    print(f'Native VCP port: {port} @ {BAUD} baud\n')

    attempts = [
        ('dtr_on_open',   lambda s: setattr(s, 'dtr', True)),
        ('dtr_cycle',     lambda s: (setattr(s, 'dtr', False), time.sleep(0.15), setattr(s, 'dtr', True))),
        ('dtr_rts_on',    lambda s: (setattr(s, 'dtr', True), setattr(s, 'rts', True))),
    ]
    for label, setup in attempts:
        try:
            data, ok = attempt(port, label, setup)
        except Exception as e:
            print(f'  [ ERR ] {label:<26} {e}')
            continue
        if ok:
            f0 = data.count(0xF0)
            print(f'\n==== AUTO-DUMP CAPTURED via kernel VCP ====')
            print(f'  trigger: {label}')
            print(f'  {len(data)} bytes, {f0} F0 markers (full dump ~440)')
            print(f'  -> read path SOLVED natively. Wire pyserial transport into app.py.')
            sys.exit(0)
        time.sleep(1.0)

    print('\nNo auto-dump even via kernel VCP open. The trigger is something else;')
    print('next: trigger Menu->Utility->Full MIDI Dump while a capture runs, or sniff Windows open.')
    sys.exit(1)


if __name__ == '__main__':
    main()
