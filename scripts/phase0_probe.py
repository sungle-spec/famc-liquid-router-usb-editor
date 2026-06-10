#!/usr/bin/env python3
"""
Phase 0 — pyftdi probe for FAMC Liquid Router A-16 over USB-B (macOS).

Goal: prove the device enumerates and dumps its memory without touching
the editor. No protocol logic, no decoding — just open, listen, validate.

Usage:
    python scripts/phase0_probe.py             # default 12s capture
    python scripts/phase0_probe.py --seconds 20
    python scripts/phase0_probe.py --vid 0x0403 --pid 0x87C1

Outputs:
    scripts/ARTIFACTS/phase0_dump.bin       raw bytes captured
    scripts/ARTIFACTS/phase0_log.txt        diagnostic log
    scripts/ARTIFACTS/phase0_summary.json   pass/fail + metrics

Exit codes:
    0 = PASS  — device enumerated, data received, looks like a FAMC sysex stream
    1 = FAIL  — see log; specific failure mode in summary
"""
import argparse, json, os, sys, time
from pathlib import Path

ARTIFACTS = Path(__file__).parent / 'ARTIFACTS'
ARTIFACTS.mkdir(exist_ok=True)
LOG_PATH = ARTIFACTS / 'phase0_log.txt'
DUMP_PATH = ARTIFACTS / 'phase0_dump.bin'
SUMMARY_PATH = ARTIFACTS / 'phase0_summary.json'

FAMC_VID = 0x0403
FAMC_PIDS = [0x87C0, 0x87C1, 0x87C2, 0x87C3, 0x87C4, 0x87C5, 0x87C6]
LR_A16_PID = 0x87C1
FAMC_SYSEX_HEADER = bytes([0xF0, 0x00, 0x00, 0x7A])

log_lines = []
def log(msg):
    line = f'[{time.strftime("%H:%M:%S")}] {msg}'
    print(line)
    log_lines.append(line)

def write_artifacts(summary):
    LOG_PATH.write_text('\n'.join(log_lines) + '\n')
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2) + '\n')

def die(reason, hints=None, **extra):
    summary = {'status': 'FAIL', 'reason': reason, **extra}
    if hints: summary['hints'] = hints
    log(f'FAIL: {reason}')
    if hints:
        log('Hints:')
        for h in hints: log(f'  - {h}')
    write_artifacts(summary)
    sys.exit(1)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=int, default=12, help='capture duration (default 12s)')
    ap.add_argument('--vid', type=lambda x: int(x, 0), default=FAMC_VID)
    ap.add_argument('--pid', type=lambda x: int(x, 0), default=LR_A16_PID)
    ap.add_argument('--baud', type=int, default=31250)
    args = ap.parse_args()

    log(f'Phase 0 probe — FAMC LR-A16 USB-B (VID={args.vid:#06x} PID={args.pid:#06x} @ {args.baud} baud)')
    log(f'Artifacts → {ARTIFACTS}')

    # 1. Import pyftdi
    try:
        from pyftdi.ftdi import Ftdi
        from pyftdi import serialext  # noqa: F401  (registers ftdi:// URL handler)
        import pyftdi.serialext
        from usb.core import USBError
    except ImportError as e:
        die(f'pyftdi import failed: {e}',
            hints=['brew install libusb',
                   'pip install pyftdi pyusb',
                   'verify you are in the project .venv'])

    # 2. Register FAMC's full custom PID range so libusb claims any FAMC device
    for pid in FAMC_PIDS:
        Ftdi.add_custom_product(FAMC_VID, pid)
    log(f'Registered FAMC custom PIDs: {", ".join(f"{p:#06x}" for p in FAMC_PIDS)}')

    # 3. Enumerate
    try:
        devices = Ftdi.list_devices()
    except USBError as e:
        die(f'USB enumeration failed: {e}',
            hints=['check libusb installed: brew list libusb',
                   'try a different USB port',
                   'check System Settings → Privacy & Security for blocked extensions'])

    if not devices:
        die('No FTDI devices found on USB bus',
            hints=['power-cycle the LR-A16',
                   'check USB-B cable is a data cable (not power-only)',
                   'try a different USB port / hub',
                   'system_profiler SPUSBDataType | grep -B 2 -A 8 87C1'])

    log(f'Enumerated {len(devices)} FTDI device(s):')
    matching = []
    for dev_desc, ifaces in devices:
        line = f'  bus={dev_desc.bus} addr={dev_desc.address} VID={dev_desc.vid:#06x} PID={dev_desc.pid:#06x} sn={dev_desc.sn!r} desc={dev_desc.description!r}'
        log(line)
        if dev_desc.vid == args.vid and dev_desc.pid == args.pid:
            matching.append(dev_desc)

    if not matching:
        seen_pids = [f'{d.pid:#06x}' for d, _ in devices]
        die(f'No device with VID={args.vid:#06x} PID={args.pid:#06x} (saw {seen_pids})',
            hints=['confirm device is powered on',
                   'check it really is an LR-A16 not a different FAMC device',
                   f'try --pid 0x87C0 if it is a different FAMC product'])

    target = matching[0]
    log(f'Target acquired: {target.description!r} (sn={target.sn!r})')

    # 4. Open via serialext (pyserial-compatible API)
    url = f'ftdi://{args.vid:#06x}:{args.pid:#06x}'
    if target.sn:
        url += f':{target.sn}'
    url += '/1'
    log(f'Opening {url} @ {args.baud} baud')

    try:
        ser = pyftdi.serialext.serial_for_url(url, baudrate=args.baud, timeout=0.5)
    except Exception as e:
        die(f'serial_for_url failed: {e}',
            hints=['kill any other process holding the FTDI device',
                   'unplug and replug the USB cable',
                   'check kextstat | grep -i ftdi (AppleUSBFTDI should be there but not claim 87C1)'])

    # Force DTR transition to trigger auto-dump (per prior Windows investigation)
    try:
        ser.dtr = False
        time.sleep(0.1)
        ser.dtr = True
        log('DTR asserted (high) — expecting auto-dump from device')
    except Exception as e:
        log(f'DTR set warning: {e} (continuing — pyftdi may have asserted on open)')

    # 5. Capture loop
    log(f'Capturing for {args.seconds}s (read every 100ms)...')
    buf = bytearray()
    t_start = time.time()
    t_last_rx = t_start
    last_print = 0
    while time.time() - t_start < args.seconds:
        try:
            chunk = ser.read(4096)
        except Exception as e:
            log(f'Read error: {e}')
            break
        if chunk:
            buf.extend(chunk)
            t_last_rx = time.time()
        # Progress every ~2s
        if time.time() - last_print >= 2.0:
            log(f'  t={time.time()-t_start:5.1f}s  bytes={len(buf):>7}  last_rx={time.time()-t_last_rx:4.1f}s ago')
            last_print = time.time()

    try:
        ser.close()
    except Exception:
        pass

    DUMP_PATH.write_bytes(bytes(buf))
    log(f'Saved {len(buf)} bytes → {DUMP_PATH.name}')

    # 6. Validate
    if len(buf) == 0:
        die('Captured 0 bytes',
            hints=['device may not be in editor mode — power-cycle and retry',
                   'try setting DTR False then True after open (already done — try with cable replugged)',
                   'verify baud rate (default 31250 — should be exact for FT232H)',
                   'check device LCD shows normal operation, not firmware update mode'])

    f0_count = buf.count(0xF0)
    f7_count = buf.count(0xF7)
    starts_correctly = buf.startswith(FAMC_SYSEX_HEADER)
    contains_header = FAMC_SYSEX_HEADER in buf
    first_f0_at = buf.find(0xF0)
    snippet = bytes(buf[:32]).hex()

    log(f'  bytes:        {len(buf)}')
    log(f'  F0 count:     {f0_count}  (preset packets typically ~256, plus 0x0B/0x0C/0x0E records → ~440 total)')
    log(f'  F7 count:     {f7_count}')
    log(f'  first F0 at:  {first_f0_at}')
    log(f'  starts with F0 00 00 7A: {starts_correctly}')
    log(f'  contains F0 00 00 7A:    {contains_header}')
    log(f'  first 32 bytes (hex):    {snippet}')

    if not contains_header:
        die('Captured data does NOT contain FAMC sysex header (F0 00 00 7A)',
            hints=['device may not have auto-dumped — verify by triggering Menu→Utility→Full MIDI Dump and re-running',
                   'baud rate may be wrong — try --baud 38400 or --baud 115200',
                   'data may be raw FTDI status bytes only — check first 32 bytes look like garbage'],
            bytes_received=len(buf), first_32_hex=snippet)

    # Soft warnings (not failures)
    warnings = []
    if not starts_correctly:
        warnings.append(f'Stream does not START with F0 — first F0 is at offset {first_f0_at}. '
                        f'Likely benign (FTDI status bytes) but worth noting.')
    if f0_count < 100:
        warnings.append(f'Only {f0_count} F0 markers found — full dump should have ~440. '
                        f'Capture may have been truncated — try --seconds {args.seconds * 2}')

    for w in warnings: log(f'WARN: {w}')

    summary = {
        'status': 'PASS',
        'bytes_received': len(buf),
        'f0_count': f0_count,
        'f7_count': f7_count,
        'starts_with_header': starts_correctly,
        'contains_header': contains_header,
        'first_f0_at': first_f0_at,
        'first_32_hex': snippet,
        'warnings': warnings,
        'dump_path': str(DUMP_PATH),
    }
    log('')
    log('==== PHASE 0 PASS ====')
    log(f'  → dump saved to {DUMP_PATH}')
    log(f'  → ready for Phase 1 (integrate read path into app.py)')
    write_artifacts(summary)
    sys.exit(0)

if __name__ == '__main__':
    main()
