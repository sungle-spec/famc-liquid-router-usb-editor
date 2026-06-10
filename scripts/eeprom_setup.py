#!/usr/bin/env python3
"""Guided, idempotent EEPROM PID setup for the FAMC Liquid Router.

The editor needs the Router's FTDI chip at the standard FT-X product id 0x6015 so
the OS's in-box driver exposes it as a serial port. This wraps that one-time
rewrite with the safety rails it deserves:

  * detects the current product id,
  * refuses to re-write if already at 0x6015,
  * ALWAYS backs the full EEPROM up to a file and verifies the read-back BEFORE
    touching the chip,
  * supports reverting to the original custom PID from a backup,
  * is DRY-RUN by default — nothing is written unless you pass --write/--revert.

This is the scary first-run step; treat it carefully. Requires pyftdi + libusb
(`brew install libusb` / `pip install pyftdi pyusb`). Run with the Router as the
only FTDI device on the bus, or pass --url.

Usage:
  python scripts/eeprom_setup.py status
  python scripts/eeprom_setup.py backup            # save EEPROM to a timestamped file
  python scripts/eeprom_setup.py setup             # DRY-RUN: show what 'setup --write' would do
  python scripts/eeprom_setup.py setup --write     # back up, verify, then write PID 0x6015
  python scripts/eeprom_setup.py revert --from <backup.bin> --write   # restore original PID
"""
import argparse, sys, os, time

CUSTOM_PIDS = list(range(0x87C0, 0x87C7))   # FAMC custom PIDs (LR is 0x87C1)
STD_PID = 0x6015
ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ARTIFACTS')


def _eeprom(url=None):
    from pyftdi.ftdi import Ftdi
    from pyftdi.eeprom import FtdiEeprom
    for pid in CUSTOM_PIDS + [STD_PID]:
        try: Ftdi.add_custom_product(0x0403, pid)
        except ValueError: pass
    e = FtdiEeprom()
    if url:
        e.open(url)
    else:
        # Try the known PIDs until one opens.
        last = None
        for pid in [STD_PID] + CUSTOM_PIDS:
            try:
                e.open(f'ftdi://0x0403:0x{pid:04x}/1'); return e
            except Exception as ex:
                last = ex
        raise RuntimeError(f'No FTDI device found at any known PID ({last})')
    return e


def _stamp():
    # No Date in this env's helpers; use a monotonic-ish counter from the clock file.
    return time.strftime('%Y%m%d_%H%M%S', time.localtime())


def cmd_status(args):
    e = _eeprom(args.url)
    pid = e.data and (e.data[8] | (e.data[9] << 8))
    print(f'product_id = 0x{pid:04x}', '(standard FT-X — ready for the editor)' if pid == STD_PID
          else '(FAMC custom — run "setup --write" to switch)')
    e.close()


def cmd_backup(args):
    e = _eeprom(args.url)
    os.makedirs(ART, exist_ok=True)
    pid = e.data[8] | (e.data[9] << 8)
    path = args.out or os.path.join(ART, f'eeprom_backup_{pid:04x}_{_stamp()}.bin')
    open(path, 'wb').write(bytes(e.data))
    # Verify the written file matches what the chip reports.
    assert open(path, 'rb').read() == bytes(e.data), 'backup read-back mismatch!'
    print(f'Backed up {len(e.data)} bytes (PID 0x{pid:04x}) -> {path}  [verified]')
    e.close()
    return path


def cmd_setup(args):
    e = _eeprom(args.url)
    pid = e.data[8] | (e.data[9] << 8)
    if pid == STD_PID:
        print('Already at PID 0x6015 — nothing to do. The editor should see the serial port.')
        e.close(); return
    print(f'Current PID 0x{pid:04x} -> target 0x{STD_PID:04x}')
    if not args.write:
        print('DRY-RUN: re-run with --write to (1) back up + verify, then (2) write the new PID.')
        e.close(); return
    e.close()
    cmd_backup(args)                                   # safety: backup + verify first
    e = _eeprom(args.url)
    e.set_property('product_id', STD_PID); e.commit(dry_run=False); e.close()
    print('Wrote PID 0x6015. Unplug/replug the USB-B cable; the Router will appear as a serial port.')


def cmd_revert(args):
    if not args.frm or not os.path.isfile(args.frm):
        sys.exit('revert needs --from <backup.bin> (a file made by "backup")')
    data = open(args.frm, 'rb').read()
    pid = data[8] | (data[9] << 8)
    print(f'Revert target from backup: PID 0x{pid:04x} ({args.frm})')
    if not args.write:
        print('DRY-RUN: re-run with --write to restore this PID.'); return
    e = _eeprom(args.url)
    e.set_property('product_id', pid); e.commit(dry_run=False); e.close()
    print(f'Reverted to PID 0x{pid:04x}. Unplug/replug to re-enumerate.')


def main():
    ap = argparse.ArgumentParser(description='FAMC Liquid Router EEPROM PID setup (safe, dry-run default).')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('status', 'backup', 'setup', 'revert'):
        p = sub.add_parser(name)
        p.add_argument('--url', help='explicit ftdi:// URL (default: auto-detect)')
        p.add_argument('--write', action='store_true', help='actually write (otherwise dry-run)')
        if name == 'backup':
            p.add_argument('--out', help='backup file path')
        if name == 'revert':
            p.add_argument('--from', dest='frm', help='backup .bin to restore from')
            p.add_argument('--out')
        if name == 'setup':
            p.add_argument('--out')
    args = ap.parse_args()
    {'status': cmd_status, 'backup': cmd_backup, 'setup': cmd_setup, 'revert': cmd_revert}[args.cmd](args)


if __name__ == '__main__':
    main()
