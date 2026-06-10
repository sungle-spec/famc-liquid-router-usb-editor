#!/usr/bin/env python3
"""
Phase 0c — first-connect capture after a physical power-cycle.

Tests the hypothesis that the LR-A16's USB auto-dump is a once-per-physical
connection event. RUN THIS IMMEDIATELY AFTER POWER-CYCLING THE DEVICE.

Order matters:
  1. First open at 31250 with DTR+RTS asserted ASAP, NO purge (catch a dump
     that arrives during/right after open). This is the best shot — it is the
     true "first connect" after power-cycle.
  2. If 0 bytes, baud-sweep fresh connects (31250/38400/57600/115200) in case
     the USB-side UART runs at a non-MIDI rate.

Read-only. Never writes device memory.
"""
import time, sys
from pathlib import Path

ART = Path(__file__).parent / 'ARTIFACTS'
ART.mkdir(exist_ok=True)
FAMC_VID = 0x0403
FAMC_PIDS = [0x87C0, 0x87C1, 0x87C2, 0x87C3, 0x87C4, 0x87C5, 0x87C6]
LR_PID = 0x87C1
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])


def listen(ft, seconds):
    buf = bytearray()
    t0 = time.time(); last = t0
    while time.time() - t0 < seconds:
        chunk = ft.read_data(4096)
        if chunk:
            buf.extend(chunk); last = time.time()
        else:
            if buf and time.time() - last > 2.5:
                break
            time.sleep(0.02)
    return bytes(buf)


def main():
    from pyftdi.ftdi import Ftdi
    for pid in FAMC_PIDS:
        Ftdi.add_custom_product(FAMC_VID, pid)
    url = f'ftdi://{FAMC_VID:#06x}:{LR_PID:#06x}/1'

    # ---- Shot 1: true first-connect, DTR+RTS ASAP, no purge ----
    print('Shot 1: first-connect @ 31250, DTR+RTS asserted on open, no purge, 18s listen')
    ft = Ftdi()
    ft.open_from_url(url)
    try:
        ft.set_dtr_rts(True, True)   # assert before anything else
    except Exception as e:
        print(f'  (modem assert warn: {e})')
    ft.set_baudrate(31250)
    ft.set_line_property(8, 1, 'N')
    data = listen(ft, 18)
    ft.close()
    print(f'  -> {len(data)} bytes  first16={data[:16].hex()}  header={"YES" if HDR in data else "no"}')
    if data:
        (ART / 'fresh_shot1.bin').write_bytes(data)
    if HDR in data:
        print('\n==== AUTO-DUMP CAPTURED — read path solved ====')
        print('  Sequence: open -> set_dtr_rts(True,True) -> baud 31250 -> read (no purge)')
        sys.exit(0)

    # ---- Shot 2: baud sweep ----
    print('\nShot 2: baud sweep (fresh connect each), DTR+RTS asserted, 8s listen')
    for baud in (38400, 57600, 115200, 19200, 9600):
        ft = Ftdi()
        try:
            ft.open_from_url(url)
            ft.set_dtr_rts(True, True)
            ft.set_baudrate(baud)
            ft.set_line_property(8, 1, 'N')
            d = listen(ft, 8)
        finally:
            try: ft.close()
            except Exception: pass
        flag = 'HEADER' if HDR in d else ('bytes' if d else '----')
        print(f'  [{flag:>6}] {baud:>6} baud -> {len(d):>7} bytes  first16={d[:16].hex()}')
        if d:
            (ART / f'fresh_baud_{baud}.bin').write_bytes(d)
        if HDR in d:
            print(f'\n==== AUTO-DUMP at {baud} baud — read path solved (non-MIDI UART rate) ====')
            sys.exit(0)
        time.sleep(0.8)

    print('\nNo dump on any baud. Auto-dump is not software-triggerable via pyftdi modem control.')
    print('Next step: confirm the trigger by observing the Windows/Parallels VCP open,')
    print('or treat USB as request/response and probe for the solicit opcode.')
    sys.exit(1)


if __name__ == '__main__':
    main()
