#!/usr/bin/env python3
"""
Liquid Router v6 USB dump parser — reverse-engineered 2026-06-09 by cross-
referencing a v6 USB dump against a DIN dump of the same device state.

A v6 dump is: 41-byte header, then 256 fixed 250-byte preset records.

Per-record field map (offsets within the 250-byte record):
  [0:14]    name        14 ASCII chars, space-padded            VALIDATED 256/256
  [14:22]   "Pre -NNN"  display suffix (derived from preset #)
  [22]      mode        0=loop 1=route 2=fade 3=hard            VALIDATED 256/256
  [23:55]   routing     32-byte bitmap, 16 inputs x 2 bytes;    VALIDATED 256/256
                        input i row at 23+(i-1)*2, output j = bit (j-1)
  [87:103]  gains       16 bytes, 0..127 (default 0x7F)         mapped (value units TBD)
  [55:87]   trims/amps? all-zero in reference state             TODO (needs varied data)
  [103:250] loop/extra  all-zero in reference state             TODO (needs varied data)

The v6 format is cleaner than DIN (plain bytes, no nibble packing). This parser
covers the validated core fields; trims/amps/loop-groups need targeted-change
diffs to map (planned).
"""
import sys, glob, time

REC_LEN = 250
NUM_PRESETS = 256
MODE_MAP = {0: 'loop', 1: 'route', 2: 'fade', 3: 'hard'}


def records_start(dump: bytes):
    """Skip the leading F0..F7 header messages; records begin right after."""
    i = 0
    while i < len(dump) and dump[i] == 0xF0:
        end = dump.find(0xF7, i)
        if end == -1:
            break
        i = end + 1
    return i


def split_records(dump: bytes):
    """Return the 256 fixed-length preset records from a raw v6 dump."""
    start = records_start(dump)
    return [dump[start + n * REC_LEN: start + (n + 1) * REC_LEN] for n in range(NUM_PRESETS)]


def decode_record(rec: bytes):
    name = rec[0:14].decode('ascii', 'replace').rstrip()
    nick = rec[14:22].decode('ascii', 'replace').rstrip()
    mode = MODE_MAP.get(rec[22], 'loop')
    routing = []
    for i in range(1, 17):
        base = 23 + (i - 1) * 2
        bits = rec[base] | (rec[base + 1] << 8)
        for j in range(1, 17):
            if bits & (1 << (j - 1)):
                routing.append((i, j))
    gains = list(rec[87:103])    # 16 ch, direct 0..127 (default 0x7F)
    trims = list(rec[121:137])   # 16 ch, direct (ch1-2 unused on the A-16)
    amp_raw = rec[155]           # 4 amp switches, bit-packed (encoding TBD)
    return {'name': name, 'nick': nick, 'mode': mode, 'connections': routing,
            'gains': gains, 'trims': trims, 'amp_raw': amp_raw}


def parse_dump(dump: bytes):
    return [decode_record(r) for r in split_records(dump)]


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else (glob.glob('scripts/ARTIFACTS/lr_v6_*.bin') or ['scripts/ARTIFACTS/lr_usb_dump.bin'])[0]
    presets = parse_dump(open(path, 'rb').read())
    print(f'{path}: {len(presets)} presets')
    for n, p in enumerate(presets):
        if p['connections'] or p['mode'] != 'loop':
            print(f"  #{n+1:3d} {p['name']:18} mode={p['mode']:5} routing={p['connections']}")


if __name__ == '__main__':
    main()
