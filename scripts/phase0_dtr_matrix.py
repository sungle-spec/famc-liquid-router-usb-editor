#!/usr/bin/env python3
"""
Phase 0b — modem-control matrix to trigger the LR-A16 USB auto-dump.

Background: the device only dumps over USB as an *auto-dump on connect*
(DIN-side manual dump does NOT go out USB). On Windows the VCP driver
asserted DTR (and, per COM-port convention, RTS) on open, which the device
firmware treats as "editor connected" and streams all 440 packets.

phase0_probe.py only cycled DTR (False->True) and got 0 bytes. This script
sweeps the modem-control state space with a FRESH connect per test, since
the auto-dump is a connect-time event. Read-only — never writes device memory.

Each test: open -> set baud/line -> apply modem stimulus -> read N seconds.
Winner = stream starting with F0 00 00 7A.

Usage:
    python scripts/phase0_dtr_matrix.py            # 10s per test
    python scripts/phase0_dtr_matrix.py --seconds 8
"""
import argparse, time, sys
from pathlib import Path

ART = Path(__file__).parent / 'ARTIFACTS'
ART.mkdir(exist_ok=True)

FAMC_VID = 0x0403
FAMC_PIDS = [0x87C0, 0x87C1, 0x87C2, 0x87C3, 0x87C4, 0x87C5, 0x87C6]
LR_PID = 0x87C1
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])


def listen(ft, seconds):
    buf = bytearray()
    t0 = time.time()
    last = t0
    while time.time() - t0 < seconds:
        chunk = ft.read_data(4096)
        if chunk:
            buf.extend(chunk)
            last = time.time()
        else:
            if buf and time.time() - last > 2.0:
                break
            time.sleep(0.03)
    return bytes(buf)


def run_test(name, url, baud, apply_fn, seconds):
    from pyftdi.ftdi import Ftdi
    ft = Ftdi()
    try:
        ft.open_from_url(url)
        ft.set_baudrate(baud)
        ft.set_line_property(8, 1, 'N')
        ft.purge_buffers()
        apply_fn(ft)
        data = listen(ft, seconds)
    finally:
        try:
            ft.close()
        except Exception:
            pass
    ok = HDR in data
    flag = 'HIT' if ok else ('bytes' if data else '----')
    print(f'  [{flag:>5}] {name:<34} {len(data):>7} bytes  first16={data[:16].hex()}')
    if data:
        (ART / f'matrix_{name}.bin').write_bytes(data)
    return name, len(data), ok, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=int, default=10)
    ap.add_argument('--baud', type=int, default=31250)
    args = ap.parse_args()

    from pyftdi.ftdi import Ftdi
    for pid in FAMC_PIDS:
        Ftdi.add_custom_product(FAMC_VID, pid)
    url = f'ftdi://{FAMC_VID:#06x}:{LR_PID:#06x}/1'

    # Stimuli — each gets a fresh connect (auto-dump is a connect-time event)
    tests = [
        ('default_no_touch',   lambda ft: None),
        ('dtr_high',           lambda ft: ft.set_dtr(True)),
        ('rts_high',           lambda ft: ft.set_rts(True)),
        ('dtr_rts_high',       lambda ft: ft.set_dtr_rts(True, True)),
        ('dtr_low_then_high',  lambda ft: (ft.set_dtr(False), time.sleep(0.15), ft.set_dtr(True))),
        ('both_low_then_high', lambda ft: (ft.set_dtr_rts(False, False), time.sleep(0.15), ft.set_dtr_rts(True, True))),
        ('rts_high_dtr_low',   lambda ft: ft.set_dtr_rts(False, True)),
    ]

    print(f'Modem-control matrix @ {args.baud} baud, {args.seconds}s/test, fresh connect each')
    print(f'URL: {url}\n')
    results = []
    for name, fn in tests:
        try:
            results.append(run_test(name, url, args.baud, fn, args.seconds))
        except Exception as e:
            print(f'  [ ERR ] {name:<34} {e}')
            results.append((name, 0, False, b''))
        time.sleep(1.0)  # let device re-arm between connects

    hits = [r for r in results if r[2]]
    print()
    if hits:
        print('==== AUTO-DUMP TRIGGERED ====')
        for n, ln, _, _ in hits:
            print(f'  {n}: {ln} bytes')
        print('  -> use this modem-control sequence in phase0_probe.py / app.py')
        sys.exit(0)
    else:
        anybytes = [r for r in results if r[1] > 0]
        if anybytes:
            print('Partial: some bytes received but no F0 00 00 7A header.')
            print('  -> likely wrong baud (garbage framing). Re-run with --baud 38400 / 115200.')
        else:
            print('All tests 0 bytes — modem control alone is not triggering the dump.')
            print('  Next: baud sweep, or RTS/CTS hardware-flow, or capture Windows open sequence.')
        sys.exit(1)


if __name__ == '__main__':
    main()
