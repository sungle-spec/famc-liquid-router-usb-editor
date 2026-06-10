#!/usr/bin/env python3
"""
Phase 3 — USB write-path test harness (Liquid Router, v6 @230400).

HYPOTHESIS (H1): the Router accepts its proven 512-byte DIN preset packet
(`F0 00 00 7A 00 0A 01 00 <sub> 0F 0A ...F7`) over the USB serial link, the same
bytes the shipped MIDI editor sends over DIN — provided we first send the C9
handshake (Editor Mode) at the correct 230400 baud. The earlier USB-write attempt
failed because it used 31250 baud and no handshake.

We REUSE the proven encoder `splice_preset` from app.py (no new write format).
The 512-byte base packet for a preset is sourced from a committed DIN dump.

Staged, gated test on scratch preset #250 (factory default):
  python scripts/lr_usb_write.py baseline      # Stage 0: snapshot + decode #250, show base pkt
  python scripts/lr_usb_write.py identity       # Stage 1: write #250 unchanged, verify identical
  python scripts/lr_usb_write.py name "USB TEST" # Stage 2: write a name, verify
  python scripts/lr_usb_write.py field           # Stage 3: write ch3 trim=7, verify
  python scripts/lr_usb_write.py restore         # Stage 4: rewrite original, verify default

Each write self-verifies by pulling a fresh v6 dump and diffing #250's record.
Device must be on its NORMAL preset screen for the handshake (hold EXIT to leave
any menu). Nothing here touches app.py / the editor — it stays read-only.
"""
import sys, os, time, glob, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ART = os.path.join(HERE, 'ARTIFACTS')
DIN_SRC = os.path.join(ART, 'lr_din_phase1.syx')   # 256x 512-byte cmd-0A packets
PRESET = 250                                        # device #250  (index 249)
IDX = PRESET - 1
BAUD = 230400
MODEL = 0x7A


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except SystemExit:
        pass
    return mod


# app.py gives us splice_preset + parse_msg; lr_v6 gives the decoder.
app = _load(os.path.join(REPO, 'app.py'), 'appmod')
lr_v6 = _load(os.path.join(HERE, 'lr_v6.py'), 'lr_v6')


def din_packets(path):
    """Split a DIN dump into {preset_index: 512-byte cmd-0A packet}."""
    raw = open(path, 'rb').read()
    out, i = {}, 0
    while i < len(raw):
        if raw[i] == 0xF0:
            e = raw.find(0xF7, i + 1)
            if e == -1:
                break
            msg = raw[i:e + 1]
            pm = app.parse_msg(msg)
            if pm and pm.get('type') == 0x0A:
                out[pm['preset']] = msg
            i = e + 1
        else:
            i += 1
    return out


def base_packet():
    pkts = din_packets(DIN_SRC)
    if IDX not in pkts:
        sys.exit(f'Preset {PRESET} not found in {DIN_SRC}')
    return pkts[IDX]


def find_port():
    g = glob.glob('/dev/cu.usbserial-*')
    return g[0] if g else None


def usb_send(packet, settle=0.3, post=0.4):
    """Open the serial port, handshake into Editor Mode, send one packet.
    Returns any reply bytes the device emits."""
    import serial
    port = find_port()
    if not port:
        sys.exit('No /dev/cu.usbserial-* (Router plugged in and at PID 0x6015?)')
    ser = serial.Serial(port, BAUD, timeout=0.2)
    ser.dtr = True
    ser.rts = True
    time.sleep(settle)
    ser.reset_input_buffer()
    hs = bytes([0xF0, 0, 0, MODEL, 0x0F, 0x0F, 0xC9, 0, 0, 0, 0, 0xF7])
    ser.write(hs); ser.flush(); time.sleep(0.3)             # -> Editor Mode
    ser.reset_input_buffer()
    print(f'  [send] {len(packet)} bytes  head={packet[:11].hex()}  tail=..{packet[-3:].hex()}')
    ser.write(packet); ser.flush()
    time.sleep(post)                                        # let the device store it
    reply = ser.read(ser.in_waiting or 1)
    ser.close()
    if reply:
        print(f'  [reply] {len(reply)} bytes: {reply[:32].hex()}{"..." if len(reply)>32 else ""}')
    else:
        print('  [reply] (none)')
    return reply


def pull_record():
    """Pull a fresh full v6 dump and return preset #250's 250-byte record."""
    raw, port = app.usb_pull_dump()
    if len(raw) < 256 * 250:
        sys.exit(f'Short v6 dump ({len(raw)} bytes) — press [sel] on the device '
                 f'to return to the normal preset screen, then retry.')
    return lr_v6.split_records(raw)[IDX]


def decode(rec):
    return lr_v6.decode_record(rec)


def summary(rec):
    d = decode(rec)
    occ1 = [(i + 1, s) for i, s in enumerate(d['loop_g1']) if s['loop']]
    return (f"name={d['name']!r} nick={d['nick']!r} mode={d['mode']} "
            f"routing={d['connections']} trims={d['trims']} "
            f"gains[ch3,7]={d['gains'][2]},{d['gains'][6]} amps={d['amps']} g1={occ1}")


def save_baseline():
    rec = pull_record()
    open(os.path.join(ART, 'p250_baseline.bin'), 'wb').write(rec)
    return rec


def load_baseline():
    p = os.path.join(ART, 'p250_baseline.bin')
    if not os.path.exists(p):
        sys.exit('No baseline — run:  python scripts/lr_usb_write.py baseline   first.')
    return open(p, 'rb').read()


def diff_records(a, b, label_a, label_b):
    runs = [(o, a[o], b[o]) for o in range(min(len(a), len(b))) if a[o] != b[o]]
    print(f'  diff {label_a} -> {label_b}: {len(runs)} changed byte(s)')
    for o, x, y in runs:
        cx = chr(x) if 32 <= x < 127 else '.'
        cy = chr(y) if 32 <= y < 127 else '.'
        print(f'    off {o:3d}: {x:#04x}({cx}) -> {y:#04x}({cy})')
    return runs


# ── stages ──────────────────────────────────────────────────────────────────────
def cmd_baseline():
    print(f'== Stage 0: baseline for preset #{PRESET} ==')
    base = base_packet()
    print(f'  DIN base packet: {len(base)} bytes  head={base[:11].hex()}')
    rec = save_baseline()
    print('  live v6 state:', summary(rec))
    print('  saved -> ARTIFACTS/p250_baseline.bin')
    print('  (verify the DIN base name matches the live name before writing.)')


def _write_and_verify(updates, expect_changes_desc, allow_changes):
    """Send splice_preset(base, updates) and check the v6 read-back diff vs baseline.
    allow_changes: callable(runs) -> (ok: bool, msg: str)."""
    base = base_packet()
    baseline = load_baseline()
    pkt = app.splice_preset(base, updates)
    print(f'  updates={updates or "(none / identity)"}')
    usb_send(pkt)
    time.sleep(0.3)
    rec = pull_record()
    print('  read-back:', summary(rec))
    runs = diff_records(baseline, rec, 'baseline', 'after-write')
    ok, msg = allow_changes(runs)
    print(('  PASS: ' if ok else '  FAIL: ') + msg)
    return ok


def cmd_identity():
    print(f'== Stage 1: IDENTITY write to #{PRESET} (no content change) ==')
    _write_and_verify({}, 'no change',
                      lambda runs: (len(runs) == 0,
                                    'preset byte-identical after write — framing+transport OK'
                                    if len(runs) == 0 else
                                    f'{len(runs)} unexpected byte change(s) — STOP, investigate'))


def cmd_name():
    text = sys.argv[2] if len(sys.argv) > 2 else 'USB TEST'
    print(f'== Stage 2: NAME write to #{PRESET}  -> {text!r} ==')
    base = base_packet()
    baseline = load_baseline()
    pkt = app.splice_preset(base, {'name_full': text})
    usb_send(pkt)
    time.sleep(0.3)
    rec = pull_record()
    new_name = decode(rec)['name']
    print('  read-back:', summary(rec))
    runs = diff_records(baseline, rec, 'baseline', 'after-write')
    outside = [r for r in runs if not (0 <= r[0] < 14)]   # name = bytes [0:14]
    ok = (not outside) and (new_name == text.strip()[:14])
    if ok:
        print(f'  PASS: name landed as {new_name!r}; no other bytes changed.')
        print(f'  >> On the device: press [sel], select preset #{PRESET}, confirm the LCD shows {text!r}.')
    else:
        print(f'  FAIL: name={new_name!r} expected={text!r}; outside-name diffs={outside}')


def cmd_field():
    print(f'== Stage 3: FIELD write to #{PRESET}  -> ch3 trim = 7 ==')
    base = base_packet()
    baseline = load_baseline()
    trims = [None] * 16
    trims[2] = 7
    pkt = app.splice_preset(base, {'trim': trims})
    usb_send(pkt)
    time.sleep(0.3)
    rec = pull_record()
    d = decode(rec)
    print('  read-back:', summary(rec))
    runs = diff_records(baseline, rec, 'baseline', 'after-write')
    ok = (d['trims'][2] == 7 and all(t == 0 for i, t in enumerate(d['trims']) if i != 2))
    print(('  PASS: ' if ok else '  FAIL: ') +
          f"ch3 trim read back = {d['trims'][2]} (expected 7); other trims {d['trims']}")


def cmd_restore():
    print(f'== Stage 4: RESTORE #{PRESET} to factory default ==')
    base = base_packet()
    baseline = load_baseline()
    usb_send(base)            # original, unmodified packet
    time.sleep(0.3)
    rec = pull_record()
    print('  read-back:', summary(rec))
    runs = diff_records(baseline, rec, 'baseline', 'after-restore')
    ok = (len(runs) == 0)
    print(('  PASS: ' if ok else '  NOTE: ') +
          ('#%d restored to baseline (factory default).' % PRESET if ok
           else f'{len(runs)} byte(s) differ from baseline — review above.'))


CMDS = {'baseline': cmd_baseline, 'identity': cmd_identity, 'name': cmd_name,
        'field': cmd_field, 'restore': cmd_restore}

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    fn = CMDS.get(cmd)
    if not fn:
        print(__doc__)
        sys.exit(2)
    fn()
