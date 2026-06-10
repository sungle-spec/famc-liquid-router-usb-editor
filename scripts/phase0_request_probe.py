#!/usr/bin/env python3
"""
Phase 0e — request/response probe over the native kernel VCP port.

The RE doc claims the LR can't be solicited ("all requests -> 0 bytes"), but
that was over a custom-PID VCP whose WRITES were never confirmed. Now that the
EEPROM is at standard PID 0x6015 and the in-box driver gives us a real,
writable /dev/cu.usbserial, this is a fresh test: send candidate FAMC request
sysex and listen for any reply.

SAFETY: only read-style opcodes are sent --
  - standard MIDI Identity Request (universal, harmless)
  - FAMC header F0 00 00 7A 00 <NN> F7 for NN in the LF 'GET'/test range 0x04-0x0A
No button/change opcodes (0x00-0x03), nothing >= 0x0B (potential write/erase).
"""
import sys, time, glob
from pathlib import Path
import serial

ART = Path(__file__).parent / 'ARTIFACTS'
ART.mkdir(exist_ok=True)
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])
BAUD = 31250


def listen(ser, seconds):
    buf = bytearray()
    t0 = time.time(); last = t0
    while time.time() - t0 < seconds:
        n = ser.in_waiting
        chunk = ser.read(n if n else 1)
        if chunk:
            buf.extend(chunk); last = time.time()
        else:
            if buf and time.time() - last > 1.5:
                break
    return bytes(buf)


def main():
    port = (glob.glob('/dev/cu.usbserial-*') or [None])[0]
    if not port:
        print('No /dev/cu.usbserial-* found (device at PID 0x6015 + replugged?)'); sys.exit(2)
    print(f'Native VCP port: {port} @ {BAUD} baud  (read-style opcodes only)\n')

    candidates = [
        ('identity_request',  bytes.fromhex('F07E7F0601F7'),     3),
        ('famc_conn_test_0A', bytes.fromhex('F000007A000AF7'),   12),  # may trigger full dump
        ('famc_get_04',       bytes.fromhex('F000007A0004F7'),   4),
        ('famc_get_05',       bytes.fromhex('F000007A0005F7'),   4),
        ('famc_get_preset0',  bytes.fromhex('F000007A000500F7'), 4),
        ('famc_get_06',       bytes.fromhex('F000007A0006F7'),   4),
        ('famc_get_07',       bytes.fromhex('F000007A0007F7'),   4),
        ('famc_get_08',       bytes.fromhex('F000007A0008F7'),   4),
        ('famc_get_09',       bytes.fromhex('F000007A0009F7'),   4),
    ]

    ser = serial.Serial(port, BAUD, timeout=0.2)
    ser.dtr = True
    ser.rts = True
    time.sleep(0.3)
    ser.reset_input_buffer()

    hits = []
    for label, msg, secs in candidates:
        ser.reset_input_buffer()
        ser.write(msg); ser.flush()
        resp = listen(ser, secs)
        flag = 'HEADER' if HDR in resp else ('bytes' if resp else '----')
        print(f'  [{flag:>6}] {label:<18} sent={msg.hex():<16} -> {len(resp):>6} bytes  first16={resp[:16].hex()}')
        if resp:
            (ART / f'probe_{label}.bin').write_bytes(resp)
            hits.append((label, msg, resp))
        time.sleep(0.3)

    ser.close()

    print()
    if hits:
        print('==== RESPONSE(S) RECEIVED ====')
        for label, msg, resp in hits:
            print(f'  {label}: {len(resp)} bytes, {resp.count(0xF0)} F0 markers'
                  f'{"  <-- FAMC dump header!" if HDR in resp else ""}')
        print('  -> device CAN be solicited. Read path solvable via request/response.')
        sys.exit(0)
    else:
        print('No response to any read-style request. The device does not answer these opcodes.')
        print('  -> trigger is likely neither DTR nor these requests; next is a Windows-open sniff.')
        sys.exit(1)


if __name__ == '__main__':
    main()
