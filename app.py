"""
FAMC Liquid Router A-16 — USB Direct Editor (read + write)

Talks to the Router over ONE USB cable, natively on Apple Silicon — no MIDI
interface, no DIN cables, no kext. The device's FTDI EEPROM PID is set to the
standard 0x6015 so macOS exposes it as /dev/cu.usbserial-* (see USB_DIRECT_MAC.md).

  READ  : handshake into Editor Mode @230400, pull the v6 preset stream, decode.
  WRITE : send the device's 512-byte preset packet (built by splice_preset) over
          the same serial link after the handshake; the device ACKs f0 09 f7.
          The write packet is transport-agnostic with the old DIN MIDI path.

CONFIRMED PROTOCOL (the 512-byte write packet):
  256 presets, each a 512-byte sysex packet (F0 .. F7).

  Per-slot byte offsets (raw file bytes, slot = preset_idx * 512 in a full dump):
    +0x00..+0x0A   11-byte header: F0 00 00 7A 00 0A 01 00 <sub> <0F> <0A>
    +0x0B..+0x26   Full name (14 chars, nibble (hi,lo) ASCII)
    +0x27..+0x36   Nick name (8 chars, nibble (hi,lo) ASCII)
    +0x38..+0x7B   Routing matrix (decoded bytes 22-55, (lo,hi) nibble order)
    +0x7A          Loop Group 1 slot 1 (loop ref) -- experimental
    +0xB9..+0xD8   Gains ch1..ch16 ((hi,lo) nibble pairs, 0..127). ch1 hi byte
                    (0xB9) doubles as loop-group-2 slot-16's ignored odd byte.
    +0xFD..+0x11C  Trim ch1..ch16 (32 bytes, (hi,lo) order, values 0..33)
    +0x141 / +0x142  Amp switches: on-bitmap / off-bitmap, bit (amp-1).
                    Both clear = Do Nothing. (NOT per-amp value bytes.)
    +0x1FE..+0x1FF  00 F7 trailer

  NIBBLE ORDERS DIFFER ACROSS REGIONS:
    - Name / trim / amp regions use (hi, lo): byte[N]=hi, byte[N+1]=lo
    - Routing / gain regions use (lo, hi): existing nibble_dec convention

  Write: NEVER reconstruct from decoded payload alone — name lives at +0x0B
  which was previously treated as "schema" and clobbered on every write.
  Instead, start from the preset's raw bytes and splice edits in place
  (splice_preset). The write base comes from a real DIN dump of this device
  (scripts/ARTIFACTS/lr_din_phase1.syx); live v6 preset state is overlaid on top.

Run:  python app.py  →  http://localhost:5005
Deps: pip3 install flask flask-socketio pyserial   (see requirements.txt)
"""
import os, sys, time, platform, threading, secrets
from functools import wraps
from collections import defaultdict
from flask import Flask, jsonify, request, render_template_string, abort, send_file

# Resource base — works both from source and inside a PyInstaller build (bundled
# data lands under sys._MEIPASS). Use APP_DIR for any bundled asset.
APP_DIR = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
from flask_socketio import SocketIO

# Application version — shown in /api/state and the startup log. The desktop
# packaging repo (famc-liquid-router-desktop) also parses this line.
APP_VERSION = '1.0.0'

# Server port, read ONCE here so the origin/CORS guards below and __main__ agree.
# Override with FAMC_PORT; the guards derive from it, so a custom port still works.
PORT = int(os.environ.get('FAMC_PORT', '5005'))

# ── Routing protocol ───────────────────────────────────────────────────────────
ADD_TERMS = [1, 0, 2, 1]   # indexed by (out_ch-1)//4

def routing_bit_pos(in_ch, out_ch):
    return (2*(in_ch-1) + ADD_TERMS[(out_ch-1)//4],  (out_ch-1)%8)

def decode_routing(dec):
    conns = []
    for i in range(1, 17):
        for j in range(1, 17):
            bo, bit = routing_bit_pos(i, j)
            if bo == 0 and bit == 0: continue          # skip active flag
            pos = 22 + bo
            if pos < len(dec) and dec[pos] & (1<<bit):
                conns.append((i, j))
    return conns

def encode_routing(conns, tpl):
    # Decoded byte 22 (= file +0x38) has DUAL purpose:
    #   - low nibble (bits 0-3): preset MODE (0=Loop, 1=Route, 2=Fade, 3=Hard)
    #   - high nibble (bits 4-7): routing bits for in=1 → out=5..8
    # Preserve the low nibble; clear and rewrite the rest.
    dec = bytearray(tpl)
    for p in range(23, min(len(dec), 56)): dec[p] = 0
    if len(dec) > 22:
        dec[22] &= 0x0F    # keep mode nibble, clear routing nibble
    for i, j in conns:
        bo, bit = routing_bit_pos(i, j)
        pos = 22+bo
        if pos < len(dec): dec[pos] |= (1<<bit)
    return bytes(dec)

def nibble_dec(p):
    """(lo, hi) order — used by the original v10 routing/gain parser."""
    out = bytearray()
    n = min(len(p) - (1 if len(p) % 2 else 0), 498)
    for i in range(0, n, 2): out.append((p[i+1]<<4)|p[i])
    return bytes(out)

def nibble_enc(b):
    """(lo, hi) order — matches nibble_dec."""
    out = bytearray()
    for byte in b: out.append(byte&0xF); out.append((byte>>4)&0xF)
    return bytes(out)

# ── Name / trim / amp helpers (hi, lo nibble order) ────────────────────────────
NAME_FULL_OFF, NAME_FULL_LEN = 0x0B, 14   # full name: 14 chars = 28 bytes
NAME_NICK_OFF, NAME_NICK_LEN = 0x27, 8    # nick:      8 chars  = 16 bytes
TRIM_OFF, TRIM_N = 0xFD, 16               # 16 channels × 2 bytes each
AMP_N = 4                                # 4 amp/control switches
# Amp state is two bitmap bytes (RE'd 2026-06-10 via USB write→v6 read-back):
#   AMP_ON_OFF  (0x141): bit (amp-1) set = Force ON   -> v6 byte155 hi nibble
#   AMP_OFF_OFF (0x142): bit (amp-1) set = Force OFF  -> v6 byte155 lo nibble
# neither set = Do Nothing. (The old per-amp 2-byte encode_hilo at 0x140 was wrong.)
AMP_ON_OFF  = 0x141
AMP_OFF_OFF = 0x142
MODE_OFF = 0xC5                           # single byte (hi nibble); shares with gain ch7
GAIN_FILE_OFF = 0xB9                      # 16 channels × 2 bytes each, (HI,LO) order.
                                         # ch_i = (raw[0xB9+i*2]<<4)|raw[0xBA+i*2].
                                         # Probe-confirmed 2026-06-10 (clearing 0xB9
                                         # drops ch1 hi nibble, 0xBA drops ch1 lo). ch1's
                                         # hi byte (0xB9) is loop-g2 slot-16's ignored odd
                                         # byte, so no real overlap. (Was wrongly 0xB8/lo-hi.)

# Per-preset loop groups (raw, not nibble-encoded). Each group: 16 slots × 2 bytes.
#   byte[i*2]   = (init << 7) | loop_ref   (loop_ref 0=empty, 1..30 = Loop #NNN)
#   byte[i*2+1] = 0  (ignored by the device — the value byte carries init+ref)
# Confirmed by USB write/read-back: the device's v6 loop byte == this even byte.
LOOP_G1_OFF = 0x7A
LOOP_G2_OFF = 0x9A
LOOP_SLOTS_PER_GROUP = 16

# Loop definitions (global section)
LOOPDEF_BASE   = 0x020000
LOOPDEF_STRIDE = 132    # 0x84
LOOPDEF_COUNT  = 30
LOOPDEF_NAME_OFF  = 0x0B   # 14 chars, (hi,lo) nibble ASCII
LOOPDEF_NICK_OFF  = 0x27   # 8 chars,  (hi,lo) nibble ASCII
LOOPDEF_SPILL_OFF = 0x38   # 1 byte, 0=NO, 1=YES
# Channel is stored TWICE as (hi,lo) nibble pairs: Send at 0x39/0x3A, Return at
# 0x3B/0x3C (probe-confirmed via USB read-back 2026-06-10). The A-16 links them
# (Send == Return), so a write must set both. (Old code wrote only 0x3C = return lo.)
LOOPDEF_CHAN_SEND_OFF = 0x39
LOOPDEF_CHAN_RET_OFF  = 0x3B

# Mode — confirmed via M1/M2/M3 dumps 2026-04-23: stored as a single byte
# at +0x38 of each preset slot (this is the byte v10's encode_routing was
# setting to 1 as an "active flag" when connections existed — which also
# happens to be the Mix/Route mode value, explaining the accidental
# compatibility).
MODE_PRESET_OFF = 0x38
MODE_VALUES  = {'loop': 0x00, 'route': 0x01, 'fade': 0x02, 'hard': 0x03}
MODE_REVERSE = {0x00: 'loop', 0x01: 'route', 0x02: 'fade', 0x03: 'hard'}

# Global Unbuffered Wiring Ties — isolated via 4 incremental dumps
# (tie1..tie4_all_off) 2026-04-23. These are GLOBAL settings (not per-preset).
# Stored in a cmd=0x0E global record starting at 0x02C780:
#   0x02C86B bit 3:     IN1-IN2 tie    (1=YES, 0=NO)
#   0x02C86B bits 0-1:  IN2-OUT3 tie   (0b01=YES, 0b10=NO)
#   0x02C86C bit 0:     Front/Rear tie (1=YES, 0=NO)
#   0x02C86C bits 1-2:  IN1-OUT2 tie   (0b01=YES, 0b10=NO)
TIES_BYTE_B = 0x02C86B
TIES_BYTE_C = 0x02C86C
TIES_RECORD_START = 0x02C780        # start of cmd=0x0E record that contains ties
TIES_RECORD_LEN   = 512             # stride between cmd=0x0E records

def decode_global_ties(data):
    if len(data) <= TIES_BYTE_C: return None
    b1 = data[TIES_BYTE_B]
    b2 = data[TIES_BYTE_C]
    return {
        'front_rear': bool(b2 & 0x01),
        'in1_in2':    bool(b1 & 0x08),
        'in1_out2':   (b2 & 0x06) == 0x02,   # bit 1 set alone
        'in2_out3':   (b1 & 0x03) == 0x01,   # bit 0 set alone
    }

def apply_global_ties(data_bytearray, ties):
    """Mutate data_bytearray in place to reflect the ties dict."""
    b1 = data_bytearray[TIES_BYTE_B]
    b2 = data_bytearray[TIES_BYTE_C]
    # Front/Rear (bit 0 of 0x02C86C)
    b2 = (b2 | 0x01) if ties.get('front_rear') else (b2 & ~0x01)
    # IN1-IN2 (bit 3 of 0x02C86B)
    b1 = (b1 | 0x08) if ties.get('in1_in2') else (b1 & ~0x08)
    # IN1-OUT2 (bits 1-2 of 0x02C86C)
    b2 = (b2 & ~0x06) | (0x02 if ties.get('in1_out2') else 0x04)
    # IN2-OUT3 (bits 0-1 of 0x02C86B)
    b1 = (b1 & ~0x03) | (0x01 if ties.get('in2_out3') else 0x02)
    data_bytearray[TIES_BYTE_B] = b1 & 0xFF
    data_bytearray[TIES_BYTE_C] = b2 & 0xFF

# Global device settings (MIDI) — live in the SAME cmd=0x0E global record as the
# ties. Offsets below are in the DECODED global block (= the cmd-0x0B live read;
# the DIN record's payload nibble-decodes to the same bytes). A decoded offset X
# maps to the DIN (hi,lo) nibble pair at TIES_RECORD_START + 0x0B + 2*X — the
# ties already use this mapping (0x70 → 0x02C86B/0x02C86C).
# Static analysis 2026-06-11 against the official manual's Global Menu: 0x06
# matches the Sysex ID factory default (122); 0x69 matches the manual's MIDI
# channel example (0x0E → channel 15, stored 0-indexed). Run
# scripts/probe_global.py against the hardware to confirm before adding fields.
GLOBAL_SYSEX_ID_OFF     = 0x06   # display-only
GLOBAL_MIDI_CHANNEL_OFF = 0x69   # stored 0-indexed (0x00..0x0F → channel 1..16)

def _global_din_off(decoded_off):
    """DIN offset of the (hi,lo) nibble pair for a decoded global-block offset."""
    return TIES_RECORD_START + 0x0B + 2*decoded_off

def decode_global_config(data):
    """Decode global device settings from the DIN reference bytes."""
    need = _global_din_off(max(GLOBAL_SYSEX_ID_OFF, GLOBAL_MIDI_CHANNEL_OFF)) + 1
    if len(data) <= need: return None
    return {
        'midi_channel': decode_hilo_byte(data, _global_din_off(GLOBAL_MIDI_CHANNEL_OFF)) + 1,
        'sysex_id':     decode_hilo_byte(data, _global_din_off(GLOBAL_SYSEX_ID_OFF)),
    }

def apply_global_config(data_bytearray, cfg):
    """Mutate data_bytearray in place. Only fields present in cfg are written;
    Sysex ID is deliberately not writable (changing it can orphan the editor)."""
    if 'midi_channel' in cfg:
        ch = int(cfg['midi_channel'])
        if not 1 <= ch <= 16:
            raise ValueError('MIDI channel must be 1-16')
        off = _global_din_off(GLOBAL_MIDI_CHANNEL_OFF)
        data_bytearray[off:off+2] = encode_hilo_byte(ch - 1)

def decode_hilo_string(raw, off, n_chars):
    out = bytearray()
    for i in range(n_chars):
        hi = raw[off + i*2]; lo = raw[off + i*2 + 1]
        if hi > 0x0F or lo > 0x0F: break
        b = (hi << 4) | lo
        if b == 0: break
        out.append(b)
    return out.decode('ascii', errors='replace').rstrip()

def encode_hilo_string(s, n_chars):
    """Pad/truncate s to n_chars ASCII chars, encode as (hi,lo) nibble pairs."""
    padded = (s or '').encode('ascii', errors='replace')[:n_chars].ljust(n_chars, b' ')
    out = bytearray()
    for b in padded:
        out.append((b >> 4) & 0xF)
        out.append(b & 0xF)
    return bytes(out)

def decode_hilo_byte(raw, off):
    return ((raw[off] & 0xF) << 4) | (raw[off+1] & 0xF)

def encode_hilo_byte(val):
    return bytes([(val >> 4) & 0xF, val & 0xF])

def decode_lohi_byte(raw, off):
    return ((raw[off+1] & 0xF) << 4) | (raw[off] & 0xF)

def decode_trims(raw):
    return [decode_hilo_byte(raw, TRIM_OFF + i*2) for i in range(TRIM_N)]

def decode_amps(raw):
    on_map  = raw[AMP_ON_OFF]  if len(raw) > AMP_ON_OFF  else 0
    off_map = raw[AMP_OFF_OFF] if len(raw) > AMP_OFF_OFF else 0
    return [1 if (on_map >> i) & 1 else 2 if (off_map >> i) & 1 else 0
            for i in range(AMP_N)]   # 0=Do Nothing, 1=Force ON, 2=Force OFF

def decode_gains(raw):
    return [decode_hilo_byte(raw, GAIN_FILE_OFF + i*2) for i in range(16)]

def decode_mode(raw):
    """Mode byte at preset-slot +0x38.
      0 = Loop Switch, 1 = Mix/Route, 2 = Fade Mute, 3 = Hard Mute
    """
    if len(raw) <= MODE_PRESET_OFF:
        return 'loop'
    return MODE_REVERSE.get(raw[MODE_PRESET_OFF] & 0x0F, 'loop')

def decode_loop_group(raw, group_off):
    """Return list of 16 slots as {'loop': 0..30, 'init': 'on'|'off'}.

    Each slot's value byte (even offset) is the device's v6 loop byte:
    bit 7 = init ON, low 7 bits = loop_ref (0 = empty). The odd byte is unused.
    """
    slots = []
    for i in range(LOOP_SLOTS_PER_GROUP):
        b = raw[group_off + i*2]
        slots.append({'loop': b & 0x7F, 'init': 'on' if (b & 0x80) else 'off'})
    return slots

def encode_loop_group(slots):
    """Convert list of 16 slot dicts into 32 raw bytes.

    The device's v6 loop byte goes in the even byte: (init<<7) | loop_ref.
    The odd byte is ignored by the device (verified via USB write/read-back
    2026-06-10: writing even=0x03/odd=0x08 read back as init-OFF, proving the
    flag byte does nothing). Empty slot (loop_ref 0) → 0x00.

    Slot 1 firmware quirk: the A-16 treats the first assigned slot of each
    group as the input/source and always loads it bypassed regardless of init.
    """
    out = bytearray(LOOP_SLOTS_PER_GROUP * 2)
    for i, s in enumerate(slots[:LOOP_SLOTS_PER_GROUP]):
        loop_ref = max(0, min(30, int(s.get('loop', 0))))
        if loop_ref:
            init_on = s.get('init', 'on') == 'on'
            out[i*2] = (0x80 if init_on else 0) | loop_ref
    return bytes(out)

# ── Loop definition helpers (global section) ───────────────────────────────────
def loopdef_off(idx):
    """File offset of loop-def record `idx` (0..29)."""
    return LOOPDEF_BASE + idx * LOOPDEF_STRIDE

def decode_loopdef(data, idx):
    """Read a single loop definition from the full dump bytes."""
    base = loopdef_off(idx)
    if base + LOOPDEF_STRIDE > len(data):
        return None
    return {
        'idx': idx,
        'full_name': decode_hilo_string(data, base + LOOPDEF_NAME_OFF, 14),
        'nick_name': decode_hilo_string(data, base + LOOPDEF_NICK_OFF, 8),
        'spill':     bool(data[base + LOOPDEF_SPILL_OFF]),
        'channel':   decode_hilo_byte(data, base + LOOPDEF_CHAN_SEND_OFF) + 1,  # 1..16
    }

def decode_all_loopdefs(data):
    return [decode_loopdef(data, i) for i in range(LOOPDEF_COUNT)]

def splice_loopdef(data, idx, updates):
    """Apply updates to loop-def `idx` in a full dump. Returns the raw 132-byte
    sysex packet for that loop def (so it can be transmitted). Also mirrors
    the channel byte at the separate ~0x02CAxx location — firmware keeps these
    in sync automatically when edited via the device front panel.

    updates: dict with any of full_name, nick_name, spill, channel (1..16).
    """
    base = loopdef_off(idx)
    # Work on a mutable copy of the whole dump so we can also tweak mirrors
    out = bytearray(data)

    if 'full_name' in updates and updates['full_name'] is not None:
        enc = encode_hilo_string(updates['full_name'], 14)
        out[base + LOOPDEF_NAME_OFF : base + LOOPDEF_NAME_OFF + len(enc)] = enc
    if 'nick_name' in updates and updates['nick_name'] is not None:
        enc = encode_hilo_string(updates['nick_name'], 8)
        out[base + LOOPDEF_NICK_OFF : base + LOOPDEF_NICK_OFF + len(enc)] = enc
    if 'spill' in updates and updates['spill'] is not None:
        out[base + LOOPDEF_SPILL_OFF] = 1 if updates['spill'] else 0
    if 'channel' in updates and updates['channel'] is not None:
        ch = max(1, min(16, int(updates['channel']))) - 1  # 0..15
        out[base + LOOPDEF_CHAN_SEND_OFF : base + LOOPDEF_CHAN_SEND_OFF + 2] = encode_hilo_byte(ch)
        out[base + LOOPDEF_CHAN_RET_OFF  : base + LOOPDEF_CHAN_RET_OFF  + 2] = encode_hilo_byte(ch)

    # Return the just-modified buffer plus the per-def sysex packet slice
    pkt = bytes(out[base : base + LOOPDEF_STRIDE])
    return bytes(out), pkt

def preset_sub_ch(idx):
    """Returns (sub, ch) for preset index 0-255"""
    return idx >> 4, idx & 0xF

def make_pkt(preset_idx, decoded_payload, schema):
    """Legacy builder — kept for compatibility, but splice_preset() is preferred."""
    sub, ch = preset_sub_ch(preset_idx)
    index = preset_idx * 256 + 250
    hdr = bytes([0xF0,0,0,0x7A, 0, 0x0A, 0x01,
                 sub, (index>>8)&0xF, (index>>4)&0xF, index&0xF, schema])
    return hdr + nibble_enc(decoded_payload) + bytes([0x00, 0xF7])

def splice_preset(raw, updates):
    """Start from an existing preset's raw 512-byte sysex packet and apply updates.
    This preserves all unknown regions (name, mode, loop-group bytes, etc.) that
    the old make_pkt would have clobbered.

    updates keys (all optional):
      name_full, name_nick   str
      trim                   list[16] 0..33 (or None to leave a channel alone)
      gains                  list[16] 0..255
      amps                   list[4]  0..2
      mode                   'loop' | 'route'
      connections            list[(in,out)]  -- replaces routing bits
    """
    out = bytearray(raw)
    # Ensure 512 bytes — pad if needed
    if len(out) < 512:
        out.extend(b'\x00' * (512 - len(out)))

    if 'name_full' in updates and updates['name_full'] is not None:
        enc = encode_hilo_string(updates['name_full'], NAME_FULL_LEN)
        out[NAME_FULL_OFF:NAME_FULL_OFF+len(enc)] = enc
    if 'name_nick' in updates and updates['name_nick'] is not None:
        enc = encode_hilo_string(updates['name_nick'], NAME_NICK_LEN)
        out[NAME_NICK_OFF:NAME_NICK_OFF+len(enc)] = enc

    if updates.get('trim'):
        for i, v in enumerate(updates['trim'][:TRIM_N]):
            if v is None: continue
            v = max(0, min(33, int(v)))
            out[TRIM_OFF + i*2:TRIM_OFF + i*2 + 2] = encode_hilo_byte(v)

    if updates.get('amps'):
        # Two bitmap bytes: on-map at 0x141, off-map at 0x142, bit (amp-1).
        on_map = off_map = 0
        for i, v in enumerate(updates['amps'][:AMP_N]):
            if v == 1:   on_map  |= (1 << i)   # Force ON
            elif v == 2: off_map |= (1 << i)   # Force OFF
        out[AMP_ON_OFF]  = on_map
        out[AMP_OFF_OFF] = off_map

    if updates.get('gains'):
        # Gains are (hi, lo) nibble pairs at +0xB9 (probe-confirmed).
        for i, v in enumerate(updates['gains'][:16]):
            if v is None: continue
            v = max(0, min(127, int(v)))
            out[GAIN_FILE_OFF + i*2:GAIN_FILE_OFF + i*2 + 2] = encode_hilo_byte(v)

    # Routing — the existing decoded-payload encoder still works, we just
    # splice its result into the slice between file +0x38 and +0x7C.
    # IMPORTANT: this zeroes bytes +0x38..+0x7B (decoded bytes 22..55) which
    # overlaps the first byte of Loop Group 1. Write loop groups AFTER.
    if 'connections' in updates:
        payload = nibble_dec(bytes(out[12:-1]))
        payload = bytearray(encode_routing(updates['connections'], payload))
        re_enc = nibble_enc(bytes(payload))
        out[12:12+len(re_enc)] = re_enc

    # Loop groups (per-preset, 16 slots × 2 bytes each). MUST come after
    # routing encoding because Group 1's first byte sits inside the routing
    # region and would otherwise be zeroed.
    if updates.get('loop_g1') is not None:
        enc = encode_loop_group(updates['loop_g1'])
        out[LOOP_G1_OFF : LOOP_G1_OFF + len(enc)] = enc
    if updates.get('loop_g2') is not None:
        enc = encode_loop_group(updates['loop_g2'])
        out[LOOP_G2_OFF : LOOP_G2_OFF + len(enc)] = enc

    # Mode — confirmed at +0x38 low nibble (0=Loop, 1=Route, 2=Fade, 3=Hard).
    # Preserves the high nibble (routing bits for in=1 → out=5..8).
    if updates.get('mode') in MODE_VALUES:
        nib = MODE_VALUES[updates['mode']]
        out[MODE_PRESET_OFF] = (out[MODE_PRESET_OFF] & 0xF0) | nib

    # Ensure trailer
    if len(out) >= 2:
        out[-2] = 0x00
        out[-1] = 0xF7
    return bytes(out)

def parse_msg(data):
    if len(data)<13 or data[0]!=0xF0 or list(data[1:4])!=[0,0,0x7A]: return None
    sub=data[7]; ch_=data[8]
    raw = bytes(data)
    return {'type':data[5], 'sub':sub, 'ch':ch_,
            'preset': (sub<<4)|ch_,
            'index': (data[8]<<8)|(data[9]<<4)|data[10],
            'schema': data[11],
            'decoded': nibble_dec(data[12:-1]),
            'raw': raw,
            # Convenience decoded fields (only meaningful for type 0x0A preset msgs):
            'name_full': decode_hilo_string(raw, NAME_FULL_OFF, NAME_FULL_LEN) if len(raw)>=NAME_FULL_OFF+NAME_FULL_LEN*2 else '',
            'name_nick': decode_hilo_string(raw, NAME_NICK_OFF, NAME_NICK_LEN) if len(raw)>=NAME_NICK_OFF+NAME_NICK_LEN*2 else '',
            'trim':  decode_trims(raw)  if len(raw)>TRIM_OFF+TRIM_N*2 else [0]*16,
            'amps':  decode_amps(raw)   if len(raw)>AMP_OFF_OFF else [0]*4,
            'gains': decode_gains(raw)  if len(raw)>GAIN_FILE_OFF+32 else [127]*16,
            'mode':  decode_mode(raw)   if len(raw)>MODE_OFF else 'loop',
            'loop_g1': decode_loop_group(raw, LOOP_G1_OFF)
                       if len(raw) >= LOOP_G1_OFF + LOOP_SLOTS_PER_GROUP*2 else None,
            'loop_g2': decode_loop_group(raw, LOOP_G2_OFF)
                       if len(raw) >= LOOP_G2_OFF + LOOP_SLOTS_PER_GROUP*2 else None,
            }

# ── App state ──────────────────────────────────────────────────────────────────
dump_msgs = []
dump_map  = {}          # preset_index → msg  (type 0x0A only)
dump_raw  = b''         # full loaded file bytes (used for loop-def access)
# Where dump_msgs came from. Connect loads the BUNDLED reference .syx as the write-base,
# so dump_msgs is a snapshot of that file, NOT a read of the attached device — re-sending
# it would revert the device to the reference. Restore is therefore only offered when the
# user explicitly loaded their own .syx (see api_load_bytes / api_restore_all).
_restore_src = None     # None = not restorable, else the loaded backup's filename
loopdefs  = []          # list of 30 loop-def dicts (from decode_loopdef)
# Loop-def / tie source toggle (set at connect; see usb_load / apply_aux_source).
_din_pristine = b''     # dump_raw BEFORE the live aux overlay (= capture-time reference)
_live_aux     = None    # (live_loopdefs, live_ties) decoded from cmd 0x08/0x0B, or None
_live_global_cfg = None # live global device settings (MIDI channel etc.) from cmd 0x0B, or None
aux_source    = 'live'  # 'live' | 'reference' — which one is currently overlaid
log_msgs  = []
PRESET_NAMES = [f'Preset {i+1}' for i in range(256)]
CHAN_NAMES   = ['GTR IN'] + [f'Return {i}' for i in range(2,17)]
OUT_NAMES    = [f'Send {i}' for i in range(1,17)]

def log(lv, msg):
    log_msgs.append({'ts':time.strftime('%H:%M:%S'),'level':lv,'msg':msg})
    if len(log_msgs)>500: log_msgs.pop(0)
    print(f"[{lv}] {msg}")

def load_bytes(data_bytes):
    global dump_msgs, dump_map, dump_raw, loopdefs, PRESET_NAMES, CHAN_NAMES, OUT_NAMES
    dump_raw = bytes(data_bytes)
    msgs=[]; i=0
    while i<len(data_bytes):
        if data_bytes[i]==0xF0:
            end=data_bytes.find(b'\xf7',i)
            if end!=-1:
                m=parse_msg(data_bytes[i:end+1])
                if m: msgs.append(m)
                i=end+1
            else: i+=1
        else: i+=1
    dump_msgs=msgs; dump_map={}
    for m in msgs:
        if m['type']==0x0A:
            dump_map[m['preset']]=m

    # Decode the 30 loop definitions from the global section of the raw file
    loopdefs = decode_all_loopdefs(dump_raw) if len(dump_raw) >= LOOPDEF_BASE + LOOPDEF_COUNT*LOOPDEF_STRIDE else []

    # Populate preset name cache from decoded sysex.
    for idx, m in dump_map.items():
        nm = m.get('name_full','').strip()
        if nm and idx < len(PRESET_NAMES):
            PRESET_NAMES[idx] = nm

    # Channel name records use sysex command 0x0E. Each record stores an 8-char
    # name at +0x0B using the same (hi,lo) ASCII encoding as preset names.
    # sub byte (+0x07) tells us channel index (1..16 for returns; 0x80+ for sends?).
    for m in msgs:
        if m.get('type') != 0x0E: continue
        sub = m.get('sub', 0)
        raw = m.get('raw', b'')
        if len(raw) < NAME_NICK_OFF + NAME_NICK_LEN*2: continue
        nm = decode_hilo_string(raw, NAME_FULL_OFF, NAME_NICK_LEN)
        # sub 1..16 -> return channel 1..16
        if 1 <= sub <= 16 and nm:
            CHAN_NAMES[sub-1] = nm
        # 0x80..0x8F likely = sends; handle if firmware uses that scheme
        elif 0x80 <= sub <= 0x8F and nm:
            OUT_NAMES[sub - 0x80] = nm

    log('success',f"Loaded {len(msgs)} msgs, {len(dump_map)} presets")
    return len(msgs)

# ── USB write transport ─────────────────────────────────────────────────────────
# Writes reuse the device's proven 512-byte preset packet over the USB serial
# link: handshake into Editor Mode, send the packet, read the ACK (f0 09 f7).
# Transport-agnostic with the old DIN path; validated in scripts/lr_usb_write.py.
# One lock serialises all serial access so a write and a dump can't collide.
_usb_lock = threading.Lock()

def _usb_open():
    """Open /dev/cu.usbserial-* @230400, assert DTR+RTS, handshake into Editor
    Mode. Returns an open pyserial handle (caller closes it)."""
    import serial
    port = usb_find_port()
    if not port:
        raise RuntimeError('No /dev/cu.usbserial device — Router plugged in and at PID 0x6015?')
    ser = serial.Serial(port, USB_BAUD, timeout=0.2); ser.dtr = True; ser.rts = True
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(bytes([0xF0, 0, 0, USB_MODEL, 0x0F, 0x0F, 0xC9, 0, 0, 0, 0, 0xF7]))
    ser.flush(); time.sleep(0.3); ser.reset_input_buffer()      # -> Editor Mode
    return ser

USB_WRITE_ACK = bytes([0xF0, 0x09, 0xF7])

def tx(data, ser=None, wait=0.4, require_ack=True):
    """Send one sysex packet to the device over USB and read its ACK.
    If `ser` is given (an already-handshaked port, e.g. from restore-all) it's
    reused; otherwise a fresh connection is opened/handshaked/closed under the
    serial lock. The device ACKs a preset write with f0 09 f7. With
    require_ack=False (bulk restore of mixed message types) a missing ACK is
    logged but not treated as failure."""
    own = ser is None
    acquired = False
    try:
        if own:
            _usb_lock.acquire()
            acquired = True
            ser = _usb_open()
        ser.write(bytes(data)); ser.flush()
        time.sleep(wait)
        ack = ser.read(ser.in_waiting or 1)
        acked = bool(ack) and USB_WRITE_ACK in ack
        ok = acked or not require_ack
        log('success' if ok else 'error',
            f'USB write {len(data)}B → ack {ack.hex() if ack else "(none)"}')
        return ok
    except Exception as e:
        log('error', f'USB write failed: {e}')
        return False
    finally:
        if own:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
            if acquired:
                _usb_lock.release()

# ── USB Direct transport (v6 protocol over /dev/cu.usbserial @ 230400) ──────────
# See USB_DIRECT_MAC.md. Device must be at FTDI PID 0x6015 (native serial port).
USB_BAUD  = 230400
USB_MODEL = 0x7A          # Liquid Router model byte
V6_REC_LEN = 250
_MODE_MAP = {0: 'loop', 1: 'route', 2: 'fade', 3: 'hard'}

# Write-base reference: a real full DIN dump of THIS device. The v6 USB read
# gives decoded preset fields but no 512-byte write packet (and nothing for
# global ties / loop-defs). This reference supplies the write-base packets,
# ties and loop-defs; live v6 preset state is overlaid on top at connect time.
DIN_REFERENCE = os.path.join(APP_DIR, 'scripts', 'ARTIFACTS', 'lr_din_phase1.syx')

FTDI_VID = 0x0403            # the Router's FTDI FT231X (custom PID rewritten to 0x6015)

def usb_find_port():
    """Find the Router's serial port across platforms. macOS exposes it as
    /dev/cu.usbserial-*, Linux as /dev/ttyUSB*, Windows as a COM port — on Windows
    (and as a fallback elsewhere) we match the FTDI vendor id via pyserial's
    list_ports so we don't grab an unrelated adapter. Returns a port string or None."""
    import glob
    system = platform.system()
    if system == 'Darwin':
        g = sorted(glob.glob('/dev/cu.usbserial-*'))
        if g:
            return g[0]
    elif system == 'Linux':
        # Prefer an FTDI VID match so a second USB-serial adapter is not grabbed.
        try:
            from serial.tools import list_ports
            ftdi = sorted(p.device for p in list_ports.comports()
                          if getattr(p, 'vid', None) == FTDI_VID)
            if ftdi:
                return ftdi[0]
        except Exception:
            pass
        g = sorted(glob.glob('/dev/ttyUSB*'))
        if g:
            return g[0]
    # Windows, or a fallback when the glob found nothing: enumerate by FTDI VID.
    try:
        from serial.tools import list_ports
        cands = []
        for p in list_ports.comports():
            vid = getattr(p, 'vid', None)
            desc = ((p.description or '') + ' ' + (p.device or '')).lower()
            if vid == FTDI_VID or 'usbserial' in desc or 'ftdi' in desc or 'ft231' in desc:
                cands.append(p.device)
        if cands:
            return sorted(cands)[0]
    except Exception:
        pass
    return None

def usb_pull_dump():
    """Handshake + pull a full v6 dump. Returns (raw_bytes, port_name)."""
    with _usb_lock:
        ser = _usb_open()                                   # opens + C9 handshake
        try:
            mk = lambda *body: bytes([0xF0, 0, 0, USB_MODEL, *body, 0xF7])
            for x in (0xCA, 0x05, 0x0D, 0x0F):
                ser.write(mk(0x0F, 0x0F, x)); ser.flush(); time.sleep(0.25)   # get-commands
            buf = bytearray(); t0 = time.time(); last = t0
            while time.time() - t0 < 10:
                n = ser.in_waiting; c = ser.read(n if n else 1)
                if c: buf.extend(c); last = time.time()
                elif buf and time.time() - last > 1.5: break
            return bytes(buf), ser.port
        finally:
            ser.close()

# Live loop-defs + global ties read straight from the device (not the v6 preset
# stream). Two extra get-commands, mapped 2026-06-10 against the DIN reference:
#   cmd 0x08 → 30 loop-def records, 60 bytes each, RAW (not nibble) ASCII:
#       +0x00 full name (14)   +0x0E nick (8)   +0x16 spill (0/1, probe-confirmed)
#       +0x17 channel send (0-based)   +0x18 channel return   +0x19 assigned flag
#   cmd 0x0B → 751-byte global block; byte 0x70 packs the two DIN tie nibbles:
#       high nibble = DIN tie byte-B, low nibble = DIN tie byte-C (same bit logic).
USB_LOOPDEF_REC = 60
USB_TIES_OFF    = 0x70

def usb_pull_aux():
    """Pull the live loop-defs (cmd 0x08) and global block (cmd 0x0B) on ONE
    handshake. Returns (loopdef_bytes, global_bytes). Each response is drained to
    idle before the next command so the two binary blobs don't interleave."""
    with _usb_lock:
        ser = _usb_open()
        try:
            mk = lambda *body: bytes([0xF0, 0, 0, USB_MODEL, *body, 0xF7])
            def drain():
                buf = bytearray(); t0 = time.time(); last = t0
                while time.time() - t0 < 6:
                    n = ser.in_waiting; c = ser.read(n if n else 1)
                    if c: buf.extend(c); last = time.time()
                    elif buf and time.time() - last > 1.0: break
                return bytes(buf)
            ser.write(mk(0x0F, 0x0F, 0x08)); ser.flush(); ld = drain()
            ser.write(mk(0x0F, 0x0F, 0x0B)); ser.flush(); gb = drain()
            return ld, gb
        finally:
            ser.close()

def decode_usb_loopdef(rec):
    """Decode one 60-byte cmd-0x08 loop-def record (raw ASCII, not nibble)."""
    return {
        'full_name': rec[0:14].decode('ascii', 'replace').split('\x00')[0].rstrip(),
        'nick_name': rec[0x0E:0x16].decode('ascii', 'replace').split('\x00')[0].rstrip(),
        'spill':     bool(rec[0x16]),
        'channel':   rec[0x17] + 1,        # stored 0-based → 1..16
    }

def decode_usb_loopdefs(raw):
    n = len(raw) // USB_LOOPDEF_REC
    return [decode_usb_loopdef(raw[i*USB_LOOPDEF_REC:(i+1)*USB_LOOPDEF_REC])
            for i in range(min(LOOPDEF_COUNT, n))]

def decode_usb_ties(raw):
    """Decode global ties from the cmd-0x0B block. Byte 0x70 holds the two DIN
    tie nibbles (hi = byte-B, lo = byte-C); reuse the same bit decode."""
    if len(raw) <= USB_TIES_OFF:
        return None
    b1 = (raw[USB_TIES_OFF] >> 4) & 0xF    # DIN tie byte-B
    b2 = raw[USB_TIES_OFF] & 0xF           # DIN tie byte-C
    return {
        'front_rear': bool(b2 & 0x01),
        'in1_in2':    bool(b1 & 0x08),
        'in1_out2':   (b2 & 0x06) == 0x02,
        'in2_out3':   (b1 & 0x03) == 0x01,
    }

def decode_usb_global_config(raw):
    """Decode global device settings from the cmd-0x0B block. The block's bytes
    ARE the decoded global record, so the GLOBAL_*_OFF offsets apply directly."""
    if len(raw) <= GLOBAL_MIDI_CHANNEL_OFF:
        return None
    return {
        'midi_channel': raw[GLOBAL_MIDI_CHANNEL_OFF] + 1,   # stored 0-indexed
        'sysex_id':     raw[GLOBAL_SYSEX_ID_OFF],
    }

def _v6_records(dump):
    i = 0
    while i < len(dump) and dump[i] == 0xF0:          # skip the F0..F7 header msgs
        e = dump.find(0xF7, i)
        if e == -1: break
        i = e + 1
    return [dump[i + n*V6_REC_LEN: i + (n+1)*V6_REC_LEN] for n in range(256)]

def _v6_amps(rec):
    """Amp switches at byte 155: HIGH nibble = Force-ON bitmap, LOW nibble =
    Force-OFF bitmap, bit (amp-1). Neither set = Do Nothing. (Mapped 2026-06-10
    via front-panel diff: on/off/on/off = 0x5a, all-do-nothing = 0x00.)
    Returns 4 values in UI units: 0=NONE, 1=Force ON, 2=Force OFF."""
    amp = rec[155]
    out = []
    for i in range(4):
        on = (amp >> (4 + i)) & 1
        off = (amp >> i) & 1
        out.append(1 if on else 2 if off else 0)
    return out

def _v6_decode(rec):
    conns = []
    for a in range(1, 17):
        base = 23 + (a-1)*2; bits = rec[base] | (rec[base+1] << 8)
        for b in range(1, 17):
            if bits & (1 << (b-1)): conns.append((a, b))
    # Loop-group slots: GRP 1 at [55:71], GRP 2 at [71:87]; each slot one byte
    # = (init<<7) | loop_ref (loop_ref 0=empty, 1-30=Loop #NNN). Mapped 2026-06-10.
    g1 = [{'loop': rec[55+i] & 0x7f, 'init': 'on' if rec[55+i] & 0x80 else 'off'} for i in range(16)]
    g2 = [{'loop': rec[71+i] & 0x7f, 'init': 'on' if rec[71+i] & 0x80 else 'off'} for i in range(16)]
    return {'name': rec[0:14].decode('ascii', 'replace').rstrip(),
            'nick': rec[14:22].decode('ascii', 'replace').rstrip(),
            'mode': _MODE_MAP.get(rec[22], 'loop'),
            'connections': conns,
            'gains': list(rec[87:103]),
            'trims': list(rec[121:137]),
            'amps': _v6_amps(rec),
            'loop_g1': g1, 'loop_g2': g2}

def usb_load():
    """Pull a live v6 dump over USB and build the editor model.

    The v6 read gives decoded preset fields but no 512-byte write packet. So we
    first load a real DIN reference dump of this device — populating dump_raw,
    dump_msgs (Restore-All originals) and per-preset 'raw' write-base packets —
    then overlay LIVE state on top for display: the v6 stream supplies preset
    fields, and two extra get-commands supply the rest — cmd 0x08 the 30 live
    loop-defs, cmd 0x0B the live global ties (see usb_pull_aux). dump_raw stays
    the write-base; sendPreset()/write_loopdef re-send every field, so live state
    + edits always win and the base only supplies headers + un-decoded regions."""
    # 1) DIN reference -> dump_raw / dump_msgs / dump_map(with 'raw') / loopdefs.
    #    This is the bundled write-base, not a read of the attached device, so it must
    #    NOT be offered as a restore source (see _restore_src).
    global _restore_src
    _restore_src = None
    try:
        load_bytes(open(DIN_REFERENCE, 'rb').read())
    except Exception as e:
        raise RuntimeError(f'Cannot load write-base reference {DIN_REFERENCE}: {e}')
    din_base = {idx: m.get('raw') for idx, m in dump_map.items()}
    # 2) live v6 over USB
    raw, port = usb_pull_dump()
    if len(raw) < 256 * V6_REC_LEN:
        raise RuntimeError(f'Short/garbled dump ({len(raw)} bytes) — reconnect and try again')
    recs = _v6_records(raw)
    # 3) overlay live decoded fields; keep the DIN 512-byte packet as write base
    for idx in range(256):
        p = _v6_decode(recs[idx])
        dump_map[idx] = {'connections': p['connections'], 'gains': p['gains'], 'trim': p['trims'],
                         'amps': p['amps'], 'mode': p['mode'],
                         'name_full': p['name'], 'name_nick': p['nick'],
                         'loop_g1': p['loop_g1'], 'loop_g2': p['loop_g2'],
                         'schema': 5, 'usb': True,
                         'raw': din_base.get(idx)}
        PRESET_NAMES[idx] = p['name']
    # 4) pull LIVE loop-defs (cmd 0x08) + global ties (cmd 0x0B) and stash both the
    #    capture-time reference (the DIN dump as loaded) and the live values, then
    #    overlay the live ones (default). The Loops-panel toggle flips between them
    #    via apply_aux_source() without re-pulling from USB. Non-fatal: if the aux
    #    read fails we keep the DIN reference and force 'reference' source.
    global _din_pristine, _live_aux, _live_global_cfg, aux_source
    _din_pristine = bytes(dump_raw)
    _live_aux = None
    _live_global_cfg = None
    try:
        ld_raw, gb_raw = usb_pull_aux()
        _live_aux = (decode_usb_loopdefs(ld_raw), decode_usb_ties(gb_raw))
        _live_global_cfg = decode_usb_global_config(gb_raw)
        apply_aux_source('live')
        live_ties = _live_aux[1]
        log('success', f'USB Direct: {len(_live_aux[0])} live loop-defs + ties '
                       f'({"on" if live_ties and any(live_ties.values()) else "all default"})')
    except Exception as e:
        apply_aux_source('reference')
        log('error', f'Live loop-def/tie read failed ({e}); using DIN reference for those')
    log('success', f'USB Direct: {len(recs)} live presets from {port}')
    return len(recs), port

def load_offline_reference():
    """Load the bundled DIN reference so the editor is browsable with no hardware.
    Does NOT arm Restore .syx — that requires an explicit user-loaded backup."""
    global _din_pristine, _live_aux, _live_global_cfg, aux_source, _restore_src
    load_bytes(open(DIN_REFERENCE, 'rb').read())
    _din_pristine = bytes(dump_raw)
    _live_aux = None
    _live_global_cfg = None
    aux_source = 'reference'
    _restore_src = None
    log('info', f'Offline: loaded bundled reference {os.path.basename(DIN_REFERENCE)}')
    return len(dump_map)

def apply_aux_source(source):
    """Rebuild dump_raw + loopdefs from either the live device aux read or the
    capture-time DIN reference. 'live' overlays the cmd 0x08/0x0B values onto the
    pristine DIN dump (same logic connect uses); 'reference' uses the pristine DIN
    dump as-is. Falls back to 'reference' if no live aux is available."""
    global dump_raw, loopdefs, aux_source
    if source == 'live' and _live_aux is not None:
        live_lds, live_ties = _live_aux
        nr = bytes(_din_pristine)
        for i, ld in enumerate(live_lds):
            nr, _ = splice_loopdef(nr, i, {
                'full_name': ld['full_name'], 'nick_name': ld['nick_name'],
                'spill': ld['spill'], 'channel': ld['channel']})
        nr = bytearray(nr)
        if live_ties:
            apply_global_ties(nr, live_ties)
        # Keep the global record's MIDI channel in sync with the live device —
        # without this, a ties/global write would silently revert a channel the
        # user changed on the front panel back to the capture-time value.
        if _live_global_cfg:
            apply_global_config(nr, {'midi_channel': _live_global_cfg['midi_channel']})
        dump_raw = bytes(nr)
        aux_source = 'live'
    else:
        dump_raw = bytes(_din_pristine) if _din_pristine else dump_raw
        aux_source = 'reference'
    loopdefs = decode_all_loopdefs(dump_raw)
    return aux_source

# ── Flask ──────────────────────────────────────────────────────────────────────
app=Flask(__name__)
# Per-process secret (sessions are not persisted). Override with FAMC_SECRET_KEY
# only if a stable key is required across restarts.
app.config['SECRET_KEY'] = os.environ.get('FAMC_SECRET_KEY') or secrets.token_hex(32)
# This editor is an UNAUTHENTICATED local tool that can write to your hardware.
# It must only ever be reachable from this machine — restrict Socket.IO CORS to
# the two local origins, bind localhost (see __main__), and guard every state-
# changing route with an Origin/Host allow-list + a per-process CSRF token.
# Both allow-lists derive from PORT so FAMC_PORT overrides keep working.
ALLOWED_ORIGINS = [f'http://127.0.0.1:{PORT}', f'http://localhost:{PORT}']
socketio=SocketIO(app,cors_allowed_origins=ALLOWED_ORIGINS,async_mode='threading')

# Per-process CSRF token (a fresh one each launch is fine for a single-user tool).
CSRF_TOKEN = secrets.token_urlsafe(32)
DEBUG_ENDPOINTS = False          # flipped on by --debug in __main__
_LOCAL_HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}', '127.0.0.1', 'localhost'}

def _is_local_request():
    """Reject requests whose Origin (preferred) or Host header isn't local —
    blocks another website's JS / DNS-rebinding from driving this server."""
    origin = request.headers.get('Origin')
    if origin is not None:
        hostport = origin.split('://', 1)[-1]
        return hostport in _LOCAL_HOSTS
    host = request.host or ''
    if host in _LOCAL_HOSTS:
        return True
    # Werkzeug may omit the default port from Host (`localhost` vs `localhost:80`).
    if ':' not in host and host in ('127.0.0.1', 'localhost') and PORT in (80, 443):
        return True
    return False

@app.before_request
def _guard_local_host():
    """Apply the local Host/Origin check to every route, including GETs that
    previously leaked rig data under DNS rebinding (`/api/loopdefs`, `/api/log`)."""
    if not _is_local_request():
        abort(403)

def require_local_csrf(fn):
    """Decorator for routes with state-changing methods: the request must be local
    AND carry the CSRF token. GET/HEAD pass through (safe on combined GET/POST
    routes), so reads stay open while every write is guarded."""
    @wraps(fn)
    def _wrap(*a, **kw):
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if not _is_local_request():
                abort(403, 'non-local origin')
            token = request.headers.get('X-CSRF-Token')
            if not token and request.is_json:
                token = (request.json or {}).get('_csrf')
            if token != CSRF_TOKEN:
                abort(403, 'bad or missing CSRF token')
        return fn(*a, **kw)
    return _wrap

@app.route('/api/csrf')
def api_csrf():
    if not _is_local_request():
        abort(403)
    return jsonify({'token': CSRF_TOKEN})

# ── Connection state — single source of truth for the header badge ─────────────
# The badge must never disagree with reality (it's the user's "am I about to write
# to live hardware?" signal). The server owns one state; the client renders only it.
_connected = False      # True once we've successfully read the device this session

def conn_state():
    port = usb_find_port()
    return {'connected': bool(_connected and port),
            'port': port,
            'presets': len(dump_map),
            'source': aux_source,
            'loaded': bool(dump_map),
            'restore_src': _restore_src,
            'version': APP_VERSION}

def write_refusal():
    """Why an edit must not be sent to the device yet, or None if it may be.
    Until Connect has read the device, the loaded data is the bundled reference
    (it is there from launch), and every write packet is built on top of it."""
    if not usb_find_port():
        return 'Router not found on USB. Plug it in (at PID 0x6015) and click Connect.'
    if not _connected:
        return 'Connect to the Router first.'
    return None

def emit_conn_state():
    try: socketio.emit('conn_state', conn_state())
    except Exception: pass

@app.route('/api/state')
def api_state():
    if not _is_local_request():
        abort(403)
    return jsonify(conn_state())

@app.route('/')
def index(): return render_template_string(HTML)

@app.route('/vendor/<path:fname>')
def vendor_file(fname):
    """Serve vendored client assets (e.g. socket.io) locally — no CDN needed."""
    vendor_root = os.path.realpath(os.path.join(APP_DIR, 'vendor'))
    path = os.path.realpath(os.path.join(vendor_root, fname))
    try:
        contained = os.path.commonpath([vendor_root, path]) == vendor_root
    except ValueError:
        contained = False
    if not contained or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype='application/javascript')

@app.route('/api/ports')
def api_ports():
    # Surface the USB-serial device as a single "port" so the UI populates.
    p = usb_find_port()
    dev = [{'id': 0, 'name': f'Liquid Router — USB Direct ({p.split("/")[-1]})'}] if p else []
    return jsonify({'out': dev, 'in': dev})

@app.route('/api/connect',methods=['POST'])
@require_local_csrf
def api_connect():
    # For the USB editor, "connect" = handshake + pull + decode the whole dump.
    global _connected
    try:
        n, port = usb_load()
        _connected = True
        emit_conn_state()
        return jsonify({'out': True, 'in': True, 'loaded': n, 'port': port})
    except Exception as e:
        _connected = False
        emit_conn_state()
        log('error', str(e))
        return jsonify({'out': False, 'in': False, 'error': str(e)})

@app.route('/api/load_bytes',methods=['POST'])
@require_local_csrf
def api_load_bytes():
    global _restore_src
    try:
        d=request.json; n=load_bytes(bytes(d['bytes']))
        # An explicitly loaded backup IS a valid restore source (unlike the bundled
        # reference Connect loads as its write-base).
        _restore_src = d.get('filename') or 'loaded .syx'
        emit_conn_state()
        return jsonify({'ok':True,'count':n,'presets':len(dump_map)})
    except Exception as e: log('error',str(e)); return jsonify({'ok':False,'error':str(e)})

@app.route('/api/preset/<int:pidx>')
def api_preset(pidx):
    if not _is_local_request():      # this leaks the user's rig; local-only
        abort(403)
    m=dump_map.get(pidx)
    if not m:
        return jsonify({'connections':[],'gains':[127]*16,'trim':[0]*16,
                        'amps':[0]*4,'mode':'loop','name_full':'','name_nick':'',
                        'active':False,'schema':5,'loaded':False})
    # USB model stores precomputed connections; fall back to DIN decode if present.
    conns = m['connections'] if 'connections' in m else decode_routing(m['decoded'])
    return jsonify({'connections':conns,
                    'gains':m.get('gains',[127]*16),
                    'trim':m.get('trim',[0]*16),
                    'amps':m.get('amps',[0]*4),
                    'mode':m.get('mode','loop'),
                    'name_full':m.get('name_full',''),
                    'name_nick':m.get('name_nick',''),
                    'loop_g1':m.get('loop_g1') or [{'loop':0,'init':'on'}]*16,
                    'loop_g2':m.get('loop_g2') or [{'loop':0,'init':'on'}]*16,
                    'active':bool(conns),
                    'schema':m.get('schema',5),'loaded':True})

@app.route('/api/write_preset',methods=['POST'])
@require_local_csrf
def api_write_preset():
    d=request.json; pidx=d['preset_idx']

    # Start from the preset's own raw bytes (required so we don't clobber
    # name / mode / loop bytes with header-hardcoded defaults)
    m=dump_map.get(pidx)
    if not m:
        return jsonify({'ok':False,
            'error':f'Preset {pidx+1} not in loaded dump. Load a full SysEx dump first.'})

    # SURGICAL WRITE: only splice fields the user actually changed vs the loaded
    # state. The 512-byte base packet already holds correct bytes for everything
    # else (Phase 3 proved an identity write = 0 changes), so leaving a field out
    # writes its existing value back untouched. Keeps each edit isolated.
    updates = {}
    if 'connections' in d:
        newc = [(c[0], c[1]) for c in d['connections']]
        curc = sorted(tuple(x) for x in (m.get('connections') or []))
        if sorted(newc) != curc:
            updates['connections'] = newc
    for k in ('name_full','name_nick','trim','amps','gains','mode','loop_g1','loop_g2'):
        if k in d and d[k] is not None and d[k] != m.get(k):
            updates[k] = d[k]
    if not updates:
        return jsonify({'ok':True,'bytes':0,'noop':True})   # nothing changed

    if not m.get('raw'):
        return jsonify({'ok':False,
            'error':f'No write-base for preset {pidx+1}. Click Connect to load the device.'})
    pkt = splice_preset(m['raw'], updates)
    refusal = write_refusal()
    if refusal:
        return jsonify({'ok':False, 'error':refusal})
    ok = tx(pkt)
    if ok:
        # Keep the working-state view in sync WITHOUT switching to DIN-decoded
        # values: apply the same edits to the existing v6 entry and store the new
        # base packet. (Replacing with parse_msg(pkt) would change the gains
        # representation and break the next surgical diff.) dump_msgs stays
        # immutable — it's the write-base / .syx-restore packet set.
        for k, v in updates.items():
            m[k] = v
        m['raw'] = pkt
        if 'name_full' in updates:
            PRESET_NAMES[pidx] = updates['name_full']
        return jsonify({'ok':True,'bytes':len(pkt)})
    return jsonify({'ok':False,'bytes':len(pkt),
        'error':'USB write failed. Check the activity log for details.'})

@app.route('/api/loopdefs')
def api_loopdefs():
    """Return all 30 loop definitions currently in memory."""
    return jsonify({'loopdefs': loopdefs, 'loaded': bool(dump_raw), 'source': aux_source})

@app.route('/api/aux_source', methods=['GET','POST'])
@require_local_csrf
def api_aux_source():
    """Flip the loop-def + tie display between the LIVE device read (cmd 0x08/0x0B,
    pulled at connect) and the capture-time DIN reference. No USB re-pull — both
    were captured at connect. GET just reports the current source + availability."""
    if request.method == 'GET':
        return jsonify({'source': aux_source, 'live_available': _live_aux is not None})
    want = (request.json or {}).get('source', 'live')
    src = apply_aux_source('live' if want == 'live' else 'reference')
    emit_conn_state()
    return jsonify({'ok': True, 'source': src, 'live_available': _live_aux is not None,
                    'loopdefs': loopdefs,
                    'ties': decode_global_ties(dump_raw) if dump_raw else None})

@app.route('/api/global_ties', methods=['GET','POST'])
@require_local_csrf
def api_global_ties():
    """GET returns current tie state. POST applies new state + transmits the
    containing cmd=0x0E record (512 bytes) to the device."""
    global dump_raw, _live_aux
    if request.method == 'GET':
        return jsonify({'ties': decode_global_ties(dump_raw) if dump_raw else None,
                        'loaded': bool(dump_raw)})
    # POST
    if not dump_raw:
        return jsonify({'ok':False, 'error':'Connect to the Router first.'})
    refusal = write_refusal()
    if refusal:
        return jsonify({'ok':False, 'error':refusal})
    ties = (request.json or {}).get('ties') or {}
    new_raw = bytearray(dump_raw)
    apply_global_ties(new_raw, ties)
    # Extract and transmit the containing cmd=0x0E record
    pkt = bytes(new_raw[TIES_RECORD_START : TIES_RECORD_START + TIES_RECORD_LEN])
    ok = tx(pkt)
    if ok:
        dump_raw = bytes(new_raw)
        # Keep the live-aux snapshot current (device now holds these ties).
        if _live_aux is not None:
            _live_aux = (_live_aux[0], decode_global_ties(dump_raw))
    return jsonify({'ok':ok, 'bytes':len(pkt),
                    'ties': decode_global_ties(dump_raw) if ok else None})

@app.route('/api/global_config', methods=['GET','POST'])
@require_local_csrf
def api_global_config():
    """GET returns global device settings (MIDI channel, Sysex ID). POST applies
    new values + transmits the containing cmd=0x0E record (512 bytes) — the same
    record and write path as the wiring ties."""
    global dump_raw, _live_global_cfg
    if request.method == 'GET':
        return jsonify({'config': decode_global_config(dump_raw) if dump_raw else None,
                        'loaded': bool(dump_raw)})
    # POST
    if not dump_raw:
        return jsonify({'ok':False, 'error':'Connect to the Router first.'})
    refusal = write_refusal()
    if refusal:
        return jsonify({'ok':False, 'error':refusal})
    cfg = (request.json or {}).get('config') or {}
    new_raw = bytearray(dump_raw)
    try:
        apply_global_config(new_raw, cfg)
    except (ValueError, TypeError) as e:
        return jsonify({'ok':False, 'error':str(e)})
    pkt = bytes(new_raw[TIES_RECORD_START : TIES_RECORD_START + TIES_RECORD_LEN])
    ok = tx(pkt)
    if ok:
        dump_raw = bytes(new_raw)
        # Keep the live snapshot current (device now holds these settings).
        if _live_global_cfg is not None:
            _live_global_cfg = decode_global_config(dump_raw) or _live_global_cfg
    return jsonify({'ok':ok, 'bytes':len(pkt),
                    'config': decode_global_config(dump_raw) if ok else None})

@app.route('/api/write_loopdef', methods=['POST'])
@require_local_csrf
def api_write_loopdef():
    """Apply edits to a loop definition and transmit the record sysex."""
    global dump_raw, loopdefs
    if not dump_raw:
        return jsonify({'ok':False, 'error':'Connect to the Router first.'})
    refusal = write_refusal()
    if refusal:
        return jsonify({'ok':False, 'error':refusal})
    d = request.json or {}
    idx = int(d.get('idx', -1))
    if not (0 <= idx < LOOPDEF_COUNT):
        return jsonify({'ok':False, 'error':f'Invalid loop index {idx}'})
    updates = {k: d[k] for k in ('full_name','nick_name','spill','channel') if k in d}
    new_raw, pkt = splice_loopdef(dump_raw, idx, updates)
    # Ensure the packet has a proper F7 terminator at its end; splice already
    # preserves existing bytes so as long as the source had one, we're good.
    ok = tx(pkt)
    if ok:
        dump_raw = new_raw
        loopdefs = decode_all_loopdefs(dump_raw)
        # Keep the live-aux snapshot current so a Live⇄Reference toggle reflects
        # this edit (the device now holds it).
        if _live_aux is not None:
            _live_aux[0][idx] = loopdefs[idx]
    return jsonify({'ok':ok, 'bytes':len(pkt),
                    'loopdef': loopdefs[idx] if ok else None})

@app.route('/api/restore_all',methods=['POST'])
@require_local_csrf
def api_restore_all():
    global dump_map
    if not dump_msgs: return jsonify({'ok':False,'error':'Nothing loaded'})
    # Guard: after a plain Connect, dump_msgs holds the BUNDLED reference dump, so
    # restoring would silently revert the device to that snapshot (wiping whatever the
    # user has since written). Only a .syx the user deliberately loaded is restorable.
    if not _restore_src:
        return jsonify({'ok':False,'error':
            'No backup loaded. Restore writes a .syx backup to the device — '
            'use "Load .syx…" to choose one first. (Connect alone only loads the '
            'bundled write-base reference, which is not your device\'s state.)'})
    if not usb_find_port():
        return jsonify({'ok':False,'error':'Router not found on USB. Plug it in and click Connect.'})
    total = len(dump_msgs)
    socketio.emit('restore_progress', {'sent':0,'total':total,'phase':'start'})
    sent = 0
    # One handshake, stream every original packet on the same connection.
    # Mixed message types (presets + ties + loop-defs + names) — ack is
    # best-effort here, so a quiet non-preset record doesn't abort the sweep.
    with _usb_lock:
        ser = _usb_open()
        try:
            for m in dump_msgs:
                tx(m['raw'], ser=ser, wait=0.15, require_ack=False)
                sent += 1
                if sent % 10 == 0 or sent == total:
                    socketio.emit('restore_progress',
                        {'sent':sent,'total':total,'phase':'progress'})
        finally:
            ser.close()
    # Device now matches the loaded originals — reset dump_map to them.
    new_map = {}
    for m in dump_msgs:
        if m.get('type') == 0x0A:
            new_map[m['preset']] = m
    dump_map = new_map
    socketio.emit('restore_progress',{'sent':sent,'total':total,'phase':'done'})
    return jsonify({'ok':True,'sent':sent,'total':total})

@app.route('/api/clear',methods=['POST'])
@require_local_csrf
def api_clear():
    global dump_msgs,dump_map,dump_raw,loopdefs,_din_pristine,_live_aux
    global _live_global_cfg,aux_source,_connected,_restore_src
    dump_msgs=[]; dump_map={}; dump_raw=b''; loopdefs=[]
    _din_pristine=b''; _live_aux=None; _live_global_cfg=None
    aux_source='live'; _connected=False
    _restore_src=None
    emit_conn_state()
    return jsonify({'ok':True})

@app.route('/api/send_raw',methods=['POST'])
@require_local_csrf
def api_send_raw():
    # Arbitrary-bytes-to-hardware: only available when launched with --debug.
    if not DEBUG_ENDPOINTS:
        abort(404)
    try: return jsonify({'ok':tx(bytes.fromhex(request.json.get('hex','').replace(' ','')))})
    except Exception as e: return jsonify({'ok':False,'error':str(e)})

@app.route('/api/log')
def api_log():
    try:
        since = int(request.args.get('since', 0))
    except (TypeError, ValueError):
        since = 0
    if since < 0:
        since = 0
    return jsonify({'entries':log_msgs[since:],'total':len(log_msgs)})

@app.route('/api/names',methods=['GET','POST'])
@require_local_csrf
def api_names():
    global PRESET_NAMES,CHAN_NAMES,OUT_NAMES
    if request.method=='POST':
        d=request.json
        if 'preset' in d: PRESET_NAMES=d['preset']
        if 'chan'   in d: CHAN_NAMES=d['chan']
        if 'out'    in d: OUT_NAMES=d['out']
    return jsonify({'preset':PRESET_NAMES,'chan':CHAN_NAMES,'out':OUT_NAMES})

@app.route('/api/summary')
def api_summary():
    return jsonify({'total':len(dump_msgs),'presets':len(dump_map)})

# ── HTML ───────────────────────────────────────────────────────────────────────
HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>LR A-16 Editor</title>
<script src="/vendor/socket.io.min.js"></script>
<style>
/* === LF-style skeumorphic palette ============================================ */
:root{
  --bg:#0a0a0a;--bg2:#161616;--bg3:#1e1e1e;
  --bd:#2a2a2a;--bdlt:#3a3a3a;
  --grn:#00dd55;--grn2:#00aa44;
  --lcd:#00ff44;--lcd-bg:#0a2808;
  --acc:#ff7722;--red:#cc2222;--yel:#ffcc00;--blu:#4488cc;
  --tx:#cccccc;--tx2:#888;--tx3:#555;
  /* glossy red button */
  --btnR:linear-gradient(180deg,#e04040 0%,#c02020 38%,#801010 62%,#a01818 100%);
  --btnRh:linear-gradient(180deg,#ff5555 0%,#d03030 38%,#901818 62%,#b02020 100%);
  /* glossy green button */
  --btnG:linear-gradient(180deg,#40e060 0%,#20c040 38%,#108020 62%,#18a028 100%);
  --btnGh:linear-gradient(180deg,#55ff75 0%,#30d050 38%,#189028 62%,#20b030 100%);
  /* glossy gray/chrome button */
  --btnK:linear-gradient(180deg,#707070 0%,#505050 38%,#2c2c2c 62%,#404040 100%);
  --btnKh:linear-gradient(180deg,#858585 0%,#606060 38%,#383838 62%,#505050 100%);
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%;overflow:hidden;background:var(--bg);color:var(--tx);
  font-family:'Segoe UI',Tahoma,Arial,sans-serif;font-size:11px}

/* === Title bar =============================================================== */
.hdr{height:22px;background:linear-gradient(180deg,#3a3a3a 0%,#1a1a1a 100%);
  border-bottom:1px solid #000;display:flex;align-items:center;
  padding:0 10px;gap:10px;flex-shrink:0}
.hdr-title{font-size:11px;color:#ddd;font-weight:bold;letter-spacing:0.5px}

/* === Skeumorphic glossy toolbar ============================================== */
.tb{height:72px;background:linear-gradient(180deg,#2a2a2a 0%,#0e0e0e 100%);
  border-bottom:1px solid #000;
  box-shadow:inset 0 1px 0 #3a3a3a, 0 1px 3px rgba(0,0,0,0.8);
  display:flex;align-items:center;gap:6px;padding:6px 10px;flex-shrink:0}
.tbt{min-width:58px;height:58px;border:1px solid #000;border-radius:5px;
  cursor:pointer;display:flex;flex-direction:column;align-items:center;justify-content:center;
  gap:3px;color:#fff;font-size:9px;font-weight:bold;text-align:center;user-select:none;
  text-shadow:0 1px 1px rgba(0,0,0,0.8);
  background:var(--btnK);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.35),
             inset 0 -2px 3px rgba(0,0,0,0.4),
             0 2px 3px rgba(0,0,0,0.7);
  position:relative;
}
.tbt:hover{background:var(--btnKh)}
.tbt:active{transform:translateY(1px);
  box-shadow:inset 0 1px 2px rgba(0,0,0,0.6), 0 1px 1px rgba(0,0,0,0.5)}
.tbt.red{background:var(--btnR)} .tbt.red:hover{background:var(--btnRh)}
.tbt.grn{background:var(--btnG)} .tbt.grn:hover{background:var(--btnGh)}
.tbt .ic{font-size:20px;line-height:1;text-shadow:0 1px 2px rgba(0,0,0,0.7)}
.tsep{width:1px;height:52px;background:linear-gradient(180deg,transparent,#333 50%,transparent);
  margin:0 4px;flex-shrink:0}

/* === LCD preset display (2-line green) ======================================= */
.lcd-row{height:62px;background:linear-gradient(180deg,#1a1a1a,#0a0a0a);
  border-bottom:1px solid #000;display:flex;align-items:center;gap:8px;
  padding:5px 10px;flex-shrink:0}
.lcd{flex:1;height:52px;min-width:0;
  background:linear-gradient(180deg,#0d2a0a 0%,#051a04 100%);
  border:3px solid #000;border-radius:4px;
  box-shadow:inset 0 2px 6px rgba(0,0,0,0.9),0 0 12px rgba(0,255,68,0.15);
  display:flex;align-items:center;padding:2px 12px;gap:12px;
  font-family:'Courier New','Consolas',monospace;color:var(--lcd);
  text-shadow:0 0 6px var(--lcd);}
.pnum{font-size:24px;font-weight:bold;letter-spacing:1px;flex-shrink:0}
.pname-disp{flex:1;min-width:0;font-size:14px;line-height:1.15;
  white-space:pre;overflow:hidden;text-overflow:ellipsis}
.lcd-meta{display:flex;flex-direction:column;align-items:flex-end;gap:2px;
  font-size:9px;color:#557755;font-family:'Courier New',monospace;padding-right:4px}
.conn-ind{display:flex;align-items:center;gap:5px}
.led{width:10px;height:10px;border-radius:50%;background:#551111;flex-shrink:0;
  box-shadow:inset 0 1px 2px rgba(0,0,0,0.9)}
.led.on{background:radial-gradient(circle at 30% 30%,#66ff88,#008822);
  box-shadow:0 0 8px var(--grn),inset 0 1px 2px rgba(0,0,0,0.4)}
.conn-lbl{color:#557755;text-transform:uppercase;letter-spacing:0.5px}

.lr-badge{width:70px;height:52px;border:1px solid #000;border-radius:3px;
  background:linear-gradient(180deg,#2a2a2a,#0a0a0a);
  display:flex;flex-direction:column;align-items:center;justify-content:center;
  box-shadow:inset 0 1px 0 #3a3a3a, 0 1px 2px rgba(0,0,0,0.6);flex-shrink:0}
.lr-badge .n{font-size:18px;font-weight:bold;color:#ddd;letter-spacing:1px;line-height:1}
.lr-badge .s{font-size:7px;color:#888;letter-spacing:0.5px;margin-top:2px}

/* === Body: sidebar + main ==================================================== */
.body{display:flex;height:calc(100vh - 22px - 72px - 62px)}
.sb{width:80px;background:linear-gradient(180deg,#1e1e1e,#0e0e0e);
  border-right:1px solid #000;display:flex;flex-direction:column;
  align-items:center;gap:4px;padding:8px 4px;flex-shrink:0;
  box-shadow:inset -1px 0 0 #000, inset 1px 0 0 #2a2a2a}
.sbt{width:70px;height:64px;border:1px solid #000;border-radius:4px;
  cursor:pointer;display:flex;flex-direction:column;align-items:center;
  justify-content:center;gap:3px;color:#ddd;font-size:10px;font-weight:bold;
  user-select:none;text-shadow:0 1px 1px rgba(0,0,0,0.8);
  background:var(--btnK);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.25),
             inset 0 -2px 3px rgba(0,0,0,0.4),
             0 1px 2px rgba(0,0,0,0.5)}
.sbt:hover{background:var(--btnKh)}
.sbt.act{background:var(--btnG);color:#fff;border-color:#000;
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.35),
             inset 0 -2px 3px rgba(0,0,0,0.3),
             0 0 8px rgba(0,220,80,0.45)}
.sbt .si{font-size:22px;line-height:1;text-shadow:0 1px 2px rgba(0,0,0,0.7)}

.main{flex:1;min-width:0;display:flex;flex-direction:column;overflow:hidden;background:#0e0e0e}

/* === Preset rail (vertical scrollable column) ================================ */
.ptabs{width:188px;flex-shrink:0;background:linear-gradient(180deg,#161616,#0a0a0a);
  border-right:1px solid #000;display:flex;flex-direction:column;overflow-y:auto;
  overflow-x:hidden;box-shadow:inset -1px 0 0 #2a2a2a}
.ptabs::-webkit-scrollbar{width:7px}
.ptabs::-webkit-scrollbar-thumb{background:#333;border-radius:3px}
.ptabs-hd{position:sticky;top:0;z-index:1;padding:7px 11px 8px;font-size:9px;
  font-weight:bold;letter-spacing:1px;text-transform:uppercase;color:#888;
  background:linear-gradient(180deg,#1e1e1e,#141414);border-bottom:1px solid #000}
.preset-search{display:block;width:100%;margin-top:6px;padding:5px 8px;
  background:#0f0f0f;border:1px solid #3a3a3a;border-radius:4px;color:#ddd;
  font-size:11px;font-family:inherit;text-transform:none;letter-spacing:normal;font-weight:normal}
.preset-search:focus{outline:none;border-color:#2c6e2c;box-shadow:0 0 5px rgba(0,200,80,0.3)}
.ptab{padding:13px 12px;color:#b4b4b4;font-size:12px;line-height:1.6;cursor:pointer;
  min-height:20px;box-sizing:content-box;
  border-bottom:1px solid #1c1c1c;border-left:3px solid transparent;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  font-family:'Courier New',monospace;display:block}
.ptab:nth-child(even){background:rgba(255,255,255,0.018)}
.ptab:hover{color:#fff;background:#1f1f1f}
.ptab.act{color:var(--lcd);background:#0a2008;
  border-left:3px solid var(--lcd);
  text-shadow:0 0 4px var(--lcd)}
.ptab.dirty{color:var(--yel)}
.ptab.dirty.act{color:var(--yel);border-left-color:var(--yel);
  text-shadow:0 0 4px var(--yel);background:#201a00}

/* === Loop-def / tie source toggle =========================================== */
.src-toggle{display:flex;align-items:center;gap:6px;margin-bottom:10px}
.src-lbl{font-size:10px;color:#888;font-weight:bold}
.srcb{font-size:10px;padding:3px 9px;border:1px solid #000;border-radius:3px;
  cursor:pointer;color:#aaa;background:var(--btnK);font-weight:bold}
.srcb:hover{background:var(--btnKh);color:#ddd}
.srcb.act{background:var(--btnG);color:#fff;box-shadow:0 0 6px rgba(0,220,80,0.4)}
.srcb:disabled{opacity:0.4;cursor:not-allowed}
.src-note{font-size:9px;color:#666;font-style:italic}

/* === Canvas toolbar (routes action bar) ====================================== */
.cbar{height:26px;background:linear-gradient(180deg,#202020,#0e0e0e);
  border-bottom:1px solid #000;display:flex;align-items:center;gap:4px;
  padding:0 7px;flex-shrink:0;box-shadow:inset 0 -1px 0 #2a2a2a}
.cbt{padding:3px 9px;background:var(--btnK);border:1px solid #000;
  color:#ddd;font-size:10px;font-weight:bold;cursor:pointer;border-radius:3px;
  white-space:nowrap;user-select:none;text-shadow:0 1px 1px rgba(0,0,0,0.6);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.2), 0 1px 1px rgba(0,0,0,0.5)}
.cbt:hover{background:var(--btnKh)}
.cbt:active{transform:translateY(1px)}
.cbt.g{background:var(--btnG);color:#fff}
.cbt.g:hover{background:var(--btnGh)}
.cbt.b{background:linear-gradient(180deg,#5599dd,#2266aa);color:#fff}

/* === Route canvas (patch bay) ================================================ */
.route-wrap{flex:1;display:flex;flex-direction:column;overflow:hidden}
.route-area{flex:1;display:grid;grid-template-columns:170px 1fr 170px;
  overflow:hidden;position:relative;background:#050505}
svg#rsvg{position:absolute;top:0;left:170px;pointer-events:none;z-index:5}
.jcol{background:linear-gradient(180deg,#1a1a1a,#0a0a0a);border-right:1px solid #000;
  overflow-y:auto;z-index:10;box-shadow:inset -1px 0 0 #2a2a2a}
.jcol.rc{border-right:none;border-left:1px solid #000;
  box-shadow:inset 1px 0 0 #2a2a2a}
.jcol::-webkit-scrollbar{width:4px}
.jcol::-webkit-scrollbar-thumb{background:#333}
.jch{padding:6px 9px;background:#000;border-bottom:1px solid #2a2a2a;
  font-size:9px;color:#777;letter-spacing:1.5px;text-transform:uppercase;
  font-weight:bold;text-shadow:0 1px 0 rgba(0,0,0,0.9)}
.jr{height:36px;display:flex;align-items:center;border-bottom:1px solid #1a1a1a;
  padding:0 7px;gap:6px}
.jr:hover{background:#1a1a1a}
.jr.conn{background:#0e1e0e}
.jsk{width:18px;height:18px;flex-shrink:0;border-radius:50%;cursor:pointer;
  background:radial-gradient(circle at 35% 30%,#aaa 0%,#444 50%,#222 100%);
  border:2px solid #111;
  box-shadow:inset 0 -1px 2px rgba(0,0,0,0.6),0 1px 1px rgba(0,0,0,0.8)}
.jsk:hover{transform:scale(1.12)}
.jsk.lit{background:radial-gradient(circle at 35% 30%,#66ff88 0%,#229944 50%,#004411 100%);
  box-shadow:0 0 6px var(--grn),inset 0 -1px 2px rgba(0,0,0,0.4)}
.jsk.drag{box-shadow:0 0 8px var(--yel);border-color:#886600}
.jinfo{flex:1;min-width:0}
.jn{font-size:10px;color:#ccc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  font-weight:bold}
.jid{font-size:9px;color:#666;font-family:'Courier New',monospace}
.jid.lit{color:var(--lcd);text-shadow:0 0 3px var(--lcd)}
.midcvs{background:#050505}

.sbar{height:20px;background:linear-gradient(180deg,#161616,#0a0a0a);
  border-top:1px solid #2a2a2a;display:flex;align-items:center;
  padding:0 10px;gap:14px;font-size:10px;flex-shrink:0;color:#888}
.sv{color:#ccc}
#unsaved{font-size:10px;font-weight:bold}

/* === Panels ================================================================== */
.pv{display:none;flex:1;overflow-y:auto;padding:14px;background:#0e0e0e}
.pv.act{display:block}
.pv::-webkit-scrollbar{width:8px}
.pv::-webkit-scrollbar-thumb{background:#333;border-radius:4px}

.card{background:linear-gradient(180deg,#1e1e1e,#141414);
  border:1px solid #000;border-radius:3px;padding:12px;margin-bottom:12px;
  box-shadow:inset 0 1px 0 #2a2a2a, 0 2px 4px rgba(0,0,0,0.5)}
.ct{color:var(--acc);font-size:10px;letter-spacing:1.5px;text-transform:uppercase;
  margin-bottom:10px;font-weight:bold;
  text-shadow:0 1px 0 rgba(0,0,0,0.8);border-bottom:1px solid #2a2a2a;
  padding-bottom:6px}
label{color:#888;font-size:10px;display:block;margin-bottom:3px;margin-top:6px;
  text-transform:uppercase;letter-spacing:0.5px}
select,input[type=text]{width:100%;padding:4px 8px;background:#0a0a0a;
  border:1px solid #000;color:var(--tx);font-family:inherit;font-size:11px;
  outline:none;border-radius:2px;
  box-shadow:inset 0 1px 2px rgba(0,0,0,0.6)}
select:focus,input:focus{border-color:var(--grn)}
.btn{padding:5px 12px;background:var(--btnK);border:1px solid #000;color:#ddd;
  font-size:11px;font-weight:bold;cursor:pointer;border-radius:3px;
  display:inline-block;user-select:none;
  text-shadow:0 1px 1px rgba(0,0,0,0.6);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.2), 0 1px 1px rgba(0,0,0,0.5)}
.btn:hover{background:var(--btnKh)}
.btn:active{transform:translateY(1px)}
.btn.g{background:var(--btnG);color:#fff}.btn.g:hover{background:var(--btnGh)}
.btn.r{background:var(--btnR);color:#fff}.btn.r:hover{background:var(--btnRh)}
.fg{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.f2{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.f3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}

.logw{background:#050505;border:1px solid #000;border-radius:2px;height:360px;
  overflow-y:auto;padding:8px;font-size:10px;font-family:'Courier New',monospace;
  box-shadow:inset 0 2px 4px rgba(0,0,0,0.7)}
.le{margin-bottom:1px}.le .ts{color:#444}
.le.success .m{color:var(--grn)}.le.error .m{color:#dd4444}
.le.tx .m{color:var(--blu)}.le.rx .m{color:var(--yel)}
.le.info .m{color:#aaa}
textarea{width:100%;background:#050505;border:1px solid #000;color:var(--blu);
  font-family:'Courier New',monospace;font-size:10px;padding:8px;resize:vertical;
  min-height:60px;border-radius:2px;box-shadow:inset 0 2px 4px rgba(0,0,0,0.6)}
.name-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:3px;margin-bottom:8px}

/* === Settings panel specifics ================================================ */
.f-stack{display:flex;flex-direction:column;gap:10px}
.boxlabel{font-size:10px;color:var(--acc);letter-spacing:1.2px;
  text-transform:uppercase;font-weight:bold;margin-bottom:6px;
  border-bottom:1px solid #2a2a2a;padding-bottom:4px}

.tbl{width:100%;border-collapse:collapse;font-size:10px}
.tbl th{background:linear-gradient(180deg,#2c2c2c,#1c1c1c);
  color:#bbb;text-transform:uppercase;letter-spacing:0.5px;
  padding:4px 6px;border:1px solid #000;text-align:left;font-weight:bold}
.tbl td{background:#0a0a0a;color:#ccc;padding:3px 6px;
  border:1px solid #1a1a1a;font-family:'Courier New',monospace}
.tbl tr:nth-child(even) td{background:#121212}
.tbl td select,.tbl td input{font-size:10px;padding:2px 4px;height:22px;
  font-family:'Courier New',monospace}
.tbl td.st-on{color:var(--grn);font-weight:bold}
.tbl td.st-off{color:#555}

.amp-row{display:grid;grid-template-columns:30px 1fr;gap:6px;align-items:center;
  margin-bottom:5px}
.amp-row .lbl{font-size:10px;color:#888;font-weight:bold;text-align:right}

/* Unbuffered Wiring rows */
.wire-row{display:grid;grid-template-columns:160px 120px;gap:8px;align-items:center;
  margin-bottom:5px}
.wire-lbl{font-size:10px;color:#ccc;font-weight:normal;text-align:right;
  font-family:'Courier New',monospace;letter-spacing:0.3px}
.wire-row select{width:100%}

/* Name/nick inputs at top of settings */
.preset-id-card{display:grid;grid-template-columns:80px 1fr 1fr;gap:10px;
  align-items:end}
.preset-id-card .num-big{font-size:32px;font-weight:bold;color:var(--lcd);
  font-family:'Courier New',monospace;text-shadow:0 0 6px var(--lcd);
  text-align:center;background:var(--lcd-bg);border:2px solid #000;border-radius:3px;
  padding:4px 8px;box-shadow:inset 0 2px 4px rgba(0,0,0,0.8)}
.preset-id-card input.nm,.preset-id-card input.nk{
  background:var(--lcd-bg);color:var(--lcd);
  font-family:'Courier New',monospace;font-size:13px;
  text-shadow:0 0 4px var(--lcd);border:2px solid #000;padding:5px 8px;
  box-shadow:inset 0 2px 4px rgba(0,0,0,0.8)}

/* === Vertical mixer faders (Trim / Gain) ===================================== */
.mixer{flex:1;background:linear-gradient(180deg,#181818,#0a0a0a);
  padding:20px 18px;overflow-y:auto;display:flex;flex-direction:column}
.mixer .mx-title{font-size:12px;color:var(--acc);text-transform:uppercase;
  letter-spacing:2px;font-weight:bold;margin-bottom:6px;text-align:center}
.mixer .mx-legend{font-size:10px;color:#888;text-align:center;margin-bottom:14px;
  line-height:1.4;max-width:560px;margin-left:auto;margin-right:auto}
.mixer .mx-legend b{color:#bbb}
.live-pill{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.04em;
  padding:1px 6px;border-radius:999px;background:#7c2d12;color:#fed7aa;
  border:1px solid #9a3412;vertical-align:middle;margin-left:6px}
.mixer .mx-strips{display:flex;gap:10px;justify-content:center;
  flex-wrap:nowrap;flex:1;align-items:stretch;min-height:0}
.mx-strip{width:58px;background:linear-gradient(180deg,#2a2a2a,#181818);
  border:1px solid #000;border-radius:3px;
  box-shadow:inset 0 1px 0 #3a3a3a, 0 2px 4px rgba(0,0,0,0.6);
  display:flex;flex-direction:column;align-items:center;padding:8px 0 6px 0;
  gap:6px;position:relative}
.mx-strip.disabled{opacity:0.35}
.mx-strip .mx-lbl{font-size:10px;color:#bbb;font-weight:bold;
  font-family:'Courier New',monospace;text-align:center;line-height:1.1;
  padding:0 4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;width:100%}
.mx-strip .mx-ch{font-size:14px;color:var(--lcd);font-weight:bold;
  font-family:'Courier New',monospace;text-shadow:0 0 4px var(--lcd);
  background:#0a1a08;border:1px solid #000;border-radius:2px;
  padding:2px 0;width:40px;text-align:center;
  box-shadow:inset 0 1px 2px rgba(0,0,0,0.7)}
.mx-strip .mx-val{font-size:10px;color:var(--lcd);
  font-family:'Courier New',monospace;min-height:12px;text-shadow:0 0 3px var(--lcd)}
.mx-strip.muted .mx-val{color:var(--red);text-shadow:0 0 3px var(--red)}
.mx-strip .mx-rail{flex:1;width:18px;background:linear-gradient(180deg,#050505,#1a1a1a);
  border:1px solid #000;border-radius:2px;position:relative;
  box-shadow:inset 0 1px 3px rgba(0,0,0,0.9);min-height:150px;display:flex;
  justify-content:center;align-items:stretch;padding:10px 0}
.mx-strip .mx-fader{-webkit-appearance:slider-vertical;appearance:slider-vertical;
  writing-mode:vertical-lr;direction:rtl;
  width:30px;height:100%;background:transparent;outline:none;cursor:pointer}
.mx-strip .mx-fader::-webkit-slider-runnable-track{width:4px;background:#2a2a2a}
.mx-strip .mx-fader::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;
  width:40px;height:22px;background:linear-gradient(180deg,#cccccc 0%,#888 45%,#444 55%,#666 100%);
  border:1px solid #000;border-radius:3px;cursor:pointer;
  box-shadow:inset 0 1px 0 #fff, 0 2px 3px rgba(0,0,0,0.7)}
.mx-strip .mx-fader::-moz-range-thumb{width:40px;height:22px;
  background:linear-gradient(180deg,#cccccc 0%,#888 45%,#444 55%,#666 100%);
  border:1px solid #000;border-radius:3px;cursor:pointer}
.mx-strip .mx-fader::-moz-range-track{width:4px;background:#2a2a2a}
.mx-strip.disabled .mx-fader{pointer-events:none}

/* small horizontal sliders kept as fallback / for inline use */
.sliders .chgrid{display:grid;gap:4px}
.sliders .ch{display:flex;flex-direction:column;align-items:center;gap:2px}
.sliders .ch .n{font-size:9px;color:#666}
.sliders .ch .v{font-size:9px;color:var(--lcd);font-family:'Courier New',monospace}
.sliders .ch input[type=range]{width:100%;-webkit-appearance:none;appearance:none;
  height:4px;background:#333;outline:none;cursor:pointer}
.sliders .ch input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;
  width:12px;height:12px;background:var(--grn);border-radius:50%;cursor:pointer}
.sliders .ch.muted .v{color:var(--red)}

/* AMP override buttons (in Settings) */
.amp{width:36px;height:28px;background:var(--btnK);border:1px solid #000;
  border-radius:3px;cursor:pointer;display:inline-flex;align-items:center;
  justify-content:center;color:#bbb;font-size:10px;font-weight:bold;
  user-select:none;text-shadow:0 1px 1px rgba(0,0,0,0.6);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.2), 0 1px 1px rgba(0,0,0,0.5)}
.amp.on{background:linear-gradient(180deg,#ff7733,#aa4411);color:#fff;
  border-color:#000;box-shadow:inset 0 1px 0 rgba(255,255,255,0.3),0 0 6px rgba(255,120,50,0.6)}
.amp-sel{display:inline-flex;gap:4px}
.amp-sel .amp{min-width:60px}

/* Mode dropdown in settings */
.mode-sel select{max-width:220px}

/* Header banner */
#banner{font-size:11px;font-weight:bold;padding:0 10px;flex:1;text-align:right}

/* === Device panel — skeumorphic 1U render ============================ */
.dev-wrap{display:flex;flex-direction:column;gap:18px;padding:24px 20px;align-items:center}
.dev-rack{position:relative;width:100%;max-width:920px;
  background:linear-gradient(180deg,#1c1c1c 0%,#0a0a0a 50%,#161616 100%);
  border:1px solid #000;border-radius:6px;padding:14px 60px 14px 60px;
  box-shadow:0 6px 14px rgba(0,0,0,0.7), inset 0 1px 0 rgba(255,255,255,0.08)}
.rack-ear{position:absolute;top:8px;bottom:8px;width:42px;
  background:linear-gradient(180deg,#2a2a2a 0%,#0e0e0e 100%);
  border:1px solid #000;border-radius:3px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.1)}
.rack-ear.left{left:8px}
.rack-ear.right{right:8px}
/* Rack-ear screw dimples */
.rack-ear::before, .rack-ear::after{
  content:'';position:absolute;left:50%;width:8px;height:8px;border-radius:50%;
  margin-left:-4px;background:radial-gradient(circle at 35% 30%,#666,#111);
  box-shadow:inset 0 0 1px rgba(0,0,0,0.8)}
.rack-ear::before{top:14px}
.rack-ear::after{bottom:14px}

.dev-front{position:relative;display:grid;
  grid-template-columns:170px 1fr 90px;
  gap:14px;align-items:start;
  background:linear-gradient(180deg,#0e0e0e 0%,#191919 100%);
  border:1px solid #000;border-radius:4px;padding:14px 14px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.06), inset 0 -1px 0 #000}

/* LCD */
.dev-lcd{grid-column:1;grid-row:1;
  background:linear-gradient(180deg,#7da534 0%,#90c33d 60%,#7da534 100%);
  border:3px solid #000;border-radius:3px;padding:6px 10px;
  font-family:'Courier New','Consolas',monospace;color:#0a0a0a;
  font-weight:bold;line-height:1.1;letter-spacing:0.5px;
  box-shadow:inset 0 2px 4px rgba(0,0,0,0.4),0 0 8px rgba(125,165,52,0.3);
  min-height:42px;display:flex;flex-direction:column;justify-content:center}
.dev-lcd-l1, .dev-lcd-l2{font-size:13px;text-shadow:0 0 1px rgba(0,0,0,0.4)}

/* Brand below LCD */
.dev-brand{grid-column:1;grid-row:2;font-size:9px;color:#aaa;
  letter-spacing:0.6px;margin-top:6px;text-align:center;
  font-family:'Helvetica',Arial,sans-serif}
.dev-brand b{color:#ddd;letter-spacing:-1px}

/* Buttons row + labels */
.dev-buttons{grid-column:2;grid-row:1;
  display:grid;grid-template-columns:repeat(16,1fr);gap:5px;
  align-items:end;padding:0 4px;min-height:42px}
.dev-blabels{grid-column:2;grid-row:2;display:grid;
  grid-template-columns:repeat(16,1fr);gap:1px;font-size:8px;
  color:#888;text-transform:lowercase;letter-spacing:0.3px;text-align:center;
  margin-top:6px;padding:0 4px}
.dev-blabels > div{border-top:1px solid #333;padding-top:4px}

.dev-btn{position:relative;width:100%;aspect-ratio:1/1.2;
  background:radial-gradient(ellipse at 30% 20%,#666 0%,#222 60%,#0a0a0a 100%);
  border:1px solid #000;border-radius:3px;cursor:default;
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.15),0 1px 2px rgba(0,0,0,0.6);
  display:flex;align-items:center;justify-content:center;
  font-size:7px;color:#444;font-weight:bold;user-select:none}
/* Numeric label above each button */
.dev-buttons .num{position:absolute;top:-12px;left:0;right:0;
  font-size:8px;color:#888;text-align:center;font-family:Arial}
/* Lit button states */
.dev-btn.g-on{background:radial-gradient(ellipse at 30% 20%,#aaff66 0%,#00cc44 50%,#003311 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.3),0 0 8px #00ff44,0 1px 2px rgba(0,0,0,0.6);
  color:#000}
.dev-btn.g-off{background:radial-gradient(ellipse at 30% 20%,#446644 0%,#1f3322 50%,#0a1a0a 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.1),0 1px 2px rgba(0,0,0,0.6);
  color:#244}
.dev-btn.r-on{background:radial-gradient(ellipse at 30% 20%,#ffaaaa 0%,#ee2222 50%,#330000 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.3),0 0 8px #ff3030,0 1px 2px rgba(0,0,0,0.6);
  color:#000}
.dev-btn.r-off{background:radial-gradient(ellipse at 30% 20%,#664444 0%,#3a1212 50%,#1a0808 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.1),0 1px 2px rgba(0,0,0,0.6);
  color:#422}
.dev-btn.o-on{background:radial-gradient(ellipse at 30% 20%,#ffdd99 0%,#ff8800 50%,#552200 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.3),0 0 8px #ff8800,0 1px 2px rgba(0,0,0,0.6);
  color:#000}
.dev-btn.y-on{background:radial-gradient(ellipse at 30% 20%,#ffff77 0%,#cccc00 50%,#444400 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.3),0 0 6px #cccc00,0 1px 2px rgba(0,0,0,0.6);
  color:#000}
/* Mute-mode states: every button shows a uniform "muted" indicator. */
.dev-btn.mute-hard{background:radial-gradient(ellipse at 30% 20%,#993333 0%,#5a1818 50%,#1f0808 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.15),0 0 4px #aa2222,0 1px 2px rgba(0,0,0,0.6);
  color:#933}
.dev-btn.mute-fade{background:radial-gradient(ellipse at 30% 20%,#996633 0%,#5a3318 50%,#1f1308 100%);
  box-shadow:inset 0 1px 0 rgba(255,255,255,0.15),0 0 4px #aa6622,0 1px 2px rgba(0,0,0,0.6);
  color:#a73;
  animation:mute-fade-pulse 1.6s ease-in-out infinite}
@keyframes mute-fade-pulse{
  0%,100%{box-shadow:inset 0 1px 0 rgba(255,255,255,0.15),0 0 4px #aa6622,0 1px 2px rgba(0,0,0,0.6)}
  50%   {box-shadow:inset 0 1px 0 rgba(255,255,255,0.15),0 0 1px #aa6622,0 1px 2px rgba(0,0,0,0.6)}
}

/* Right side: jack + corner tag */
.dev-jack{grid-column:3;grid-row:1;display:flex;align-items:center;
  justify-content:center;flex-direction:column;gap:6px;padding-top:4px}
.dev-jack-circle{width:34px;height:34px;border-radius:50%;
  background:radial-gradient(circle at 35% 30%,#777 0%,#333 50%,#0a0a0a 100%);
  border:2px solid #111;
  box-shadow:inset 0 -2px 4px rgba(0,0,0,0.6)}
.dev-jack-lbl{font-size:8px;color:#aaa;letter-spacing:0.5px;text-align:center;line-height:1.2}
.dev-corner-tag{grid-column:3;grid-row:2;text-align:center;font-size:14px;
  font-weight:bold;color:#ddd;font-family:'Helvetica',Arial;letter-spacing:1px;
  margin-top:6px;font-style:italic}

/* Legend */
.dev-legend{width:100%;max-width:920px;background:var(--bg2);
  border:1px solid var(--bd);border-radius:3px;padding:14px 18px;
  font-size:11px;color:#aaa}
.dev-legend-title{color:var(--acc);font-size:10px;letter-spacing:1.5px;
  text-transform:uppercase;font-weight:bold;margin-bottom:8px;
  border-bottom:1px solid #2a2a2a;padding-bottom:5px}
.dev-legend-grid{display:grid;grid-template-columns:repeat(2,1fr);gap:6px 16px}
.dev-legend-grid em{color:#666;font-style:normal;font-size:10px}
.lg-dot{display:inline-block;width:10px;height:10px;border-radius:50%;
  vertical-align:middle;margin-right:6px;border:1px solid #000}
</style>
</head>
<body>

<div id="risk-banner" style="display:none;background:#3a1c0a;border-bottom:1px solid #7c2d12;
  color:#fed7aa;font-size:11px;padding:7px 12px;display:none;align-items:center;gap:10px">
  <span>⚠ <b>Use at your own risk.</b> This editor writes to your hardware — it can overwrite
  presets, and the one-time EEPROM step can disable the device's USB port if interrupted.
  Back up before use. No warranty (see LICENSE).</span>
  <button onclick="dismissRisk()" style="margin-left:auto;background:#7c2d12;color:#fed7aa;
    border:1px solid #9a3412;border-radius:4px;padding:3px 10px;cursor:pointer;font-size:11px">Got it</button>
</div>

<div class="hdr">
  <div class="hdr-title">LR Series Editor — FAMC Liquid Router A-16</div>
  <div id="banner" style="display:none;flex:1;text-align:right;padding-right:10px;
       font-size:11px;font-weight:bold;"></div>
</div>

<!-- Glossy toolbar: file ops, presets, loops, xfer, connect -->
<div class="tb">
  <div class="tbt" onclick="openJSON()"><div class="ic">📂</div>Open</div>
  <div class="tbt" onclick="saveJSON()"><div class="ic">💾</div>Save</div>
  <div class="tsep"></div>
  <div class="tbt red" onclick="clearPreset()"><div class="ic">✕</div>Clear Settings</div>
  <div class="tbt red" onclick="resetPresetDefaults()" title="Reset this preset's every field to factory defaults (staged — review then Send)"><div class="ic">⟲</div>Reset Preset</div>
  <div class="tbt" onclick="showPanel('settings');scrollToCard('card-identity')"><div class="ic">▣</div>Presets</div>
  <div class="tbt" onclick="showPanel('loopdefs')"><div class="ic">⟲</div>Define Loops</div>
  <div class="tbt" onclick="showPanel('settings')"><div class="ic">⚙</div>Settings</div>
  <div class="tsep"></div>
  <div class="tbt grn" onclick="sendPreset()" title="Write the current preset to the device"><div class="ic">⬆</div>Send to LR</div>
  <div class="tbt grn" onclick="pushConfig()" title="Write every staged (●) preset to the device — the offline-edit push path"><div class="ic">⇈</div>Push Config</div>
  <div class="tsep"></div>
  <div class="tbt red" id="tb-restore" onclick="restoreAll()" title="DESTRUCTIVE: write a loaded .syx backup over every record on the device (load a backup first)"><div class="ic">🔄</div>Restore .syx</div>
  <div class="tbt grn" onclick="connectUSB()" title="Read the device over USB"><div class="ic">🔌</div>Connect</div>
  <!-- Hidden file inputs -->
  <input type="file" id="fi-json" accept=".json" style="display:none" onchange="onJSONFile(this)">
  <input type="file" id="fi-syx"  accept=".syx"  style="display:none" onchange="onSYXFile(this)">
</div>

<!-- LCD preset display -->
<div class="lcd-row">
  <div class="lcd">
    <div class="pnum" id="d-num">001</div>
    <div class="pname-disp" id="d-name">[ — ]
[ — ]</div>
  </div>
  <div class="lcd-meta">
    <div class="conn-ind">
      <div class="led" id="led"></div>
      <span class="conn-lbl" id="conn-lbl">not connected</span>
    </div>
    <div id="dump-status">no dump loaded</div>
    <div id="mode-indicator" style="color:#557755">Mode: —</div>
  </div>
  <div class="lr-badge">
    <div class="n">LR</div>
    <div class="s">Liquid Router</div>
  </div>
</div>

<div class="body">

<!-- Left sidebar: panel tabs -->
<div class="sb">
  <div class="sbt" id="sb-device" onclick="showPanel('device')">
    <div class="si">🖥</div>Device
  </div>
  <div class="sbt act" id="sb-settings" onclick="showPanel('settings')">
    <div class="si">⚙</div>Settings
  </div>
  <div class="sbt" id="sb-trim" onclick="showPanel('trim')">
    <div class="si">🎚</div>Trim
  </div>
  <div class="sbt" id="sb-gain" onclick="showPanel('gain')">
    <div class="si">📊</div>Gain
  </div>
  <div class="sbt" id="sb-routes" onclick="showPanel('routes')">
    <div class="si">🔌</div>Routes
  </div>
  <div class="sbt" id="sb-loopdefs" onclick="showPanel('loopdefs')">
    <div class="si">⟲</div>Loops
  </div>
  <div class="sbt" id="sb-log" onclick="showPanel('log')" style="margin-top:auto">
    <div class="si">📜</div>Log
  </div>
</div>

<!-- Preset selector rail (vertical, shared across all panels) -->
<div class="ptabs" id="ptabs">
  <div class="ptabs-hd">PRESETS (256)
    <input class="preset-search" id="preset-search" type="search" autocomplete="off"
           placeholder="Filter # / name / nick…" aria-label="Filter presets"
           oninput="applyPresetFilter()" onkeydown="presetSearchKey(event)">
  </div>
  <div id="ptab-rows"></div>
</div>

<div class="main">

<!-- ============================================================================
     Device panel — skeumorphic render of the LR A-16 front panel,
     mirroring the current preset's button states in real time.
============================================================================ -->
<div id="pnl-device" class="pv">
  <div class="dev-wrap">
    <div class="dev-rack">
      <div class="rack-ear left"></div>
      <div class="rack-ear right"></div>
      <div class="dev-front">
        <div class="dev-lcd">
          <div class="dev-lcd-l1" id="dev-lcd-l1">Liquid - Router</div>
          <div class="dev-lcd-l2" id="dev-lcd-l2">Model A16  v1.10</div>
        </div>
        <div class="dev-brand">Liquid Router <b>F<span style="font-size:140%">A</span>MC</b></div>
        <div class="dev-buttons" id="dev-buttons"></div>
        <div class="dev-blabels">
          <div style="grid-column:1/span 2">menu</div>
          <div style="grid-column:3/span 2">clear copy</div>
          <div style="grid-column:5/span 2">select preset</div>
          <div style="grid-column:7/span 2">mode</div>
          <div style="grid-column:9/span 2">route mixer</div>
          <div style="grid-column:11/span 2">gain</div>
          <div style="grid-column:13/span 2">trim</div>
          <div style="grid-column:15/span 2">amp chan switch</div>
        </div>
        <div class="dev-jack">
          <div class="dev-jack-circle"></div>
          <div class="dev-jack-lbl">CHAN 1<br>INPUT</div>
        </div>
        <div class="dev-corner-tag">A16</div>
      </div>
    </div>
    <div class="dev-legend">
      <div class="dev-legend-title">Button colour key</div>
      <div class="dev-legend-grid">
        <div><span class="lg-dot" style="background:#00ff44;box-shadow:0 0 6px #00ff44"></span> Loop active (Group 1)</div>
        <div><span class="lg-dot" style="background:#226622"></span> Loop bypassed (Group 1)</div>
        <div><span class="lg-dot" style="background:#ff3030;box-shadow:0 0 6px #ff3030"></span> Loop active (Group 2) <em>or</em> Mix-Route input</div>
        <div><span class="lg-dot" style="background:#662222"></span> Loop bypassed (Group 2) <em>or</em> Mix-Route bypassed input</div>
        <div><span class="lg-dot" style="background:#ff8800;box-shadow:0 0 6px #ff8800"></span> Mix-Route both in & out active</div>
        <div><span class="lg-dot" style="background:#222"></span> Slot empty / channel unused</div>
        <div><span class="lg-dot" style="background:#993333"></span> Hard Mute (all channels muted)</div>
        <div><span class="lg-dot" style="background:#996633"></span> Fade Mute (pulsing — fading to silence)</div>
      </div>
      <div class="dev-legend-title" style="margin-top:14px">LCD</div>
      <div style="font-size:10px;color:#888">Mirrors the current preset's number, full name and nick name.</div>
    </div>
  </div>
</div>

<!-- ============================================================================
     Settings panel — Preset Mode, Unbuffered Wiring, AMP Switch Overrides,
     Group 1/2 Loop Sequences, plus USB Connection, Backup/Restore, Names.
============================================================================ -->
<div id="pnl-settings" class="pv act">

  <!-- Preset identity row -->
  <div class="card" id="card-identity">
    <div class="ct">Preset Identity · #<span id="pi-num">001</span></div>
    <div class="preset-id-card">
      <div class="num-big" id="pi-big">001</div>
      <div><label>Full Name (14 ch)</label>
        <input type="text" class="nm" id="pp-name" maxlength="14" placeholder="(unloaded)" onchange="markDirty()"></div>
      <div><label>Nick Name (8 ch)</label>
        <input type="text" class="nk" id="pp-nick" maxlength="8" placeholder="—" onchange="markDirty()"></div>
    </div>
  </div>

  <div class="f2">
    <!-- Preset Mode + AMP Overrides -->
    <div class="card">
      <div class="ct">Preset Mode</div>
      <div class="mode-sel">
        <label title="Mode byte at preset slot +0x38. Transmitted with Send to LR.">Mode</label>
        <select id="pp-mode" onchange="markDirty()">
          <option value="loop">Loop / Switcher</option>
          <option value="route">Mix / Route</option>
          <option value="fade">Fade Mute</option>
          <option value="hard">Hard Mute</option>
        </select>
      </div>
      <div style="margin-top:12px"><label>AMP Switch Overrides</label></div>
      <div class="amp-row"><div class="lbl">#1</div>
        <div class="amp-sel">
          <div class="amp" onclick="setAmp(0,0)" id="amp1-0" title="Do Nothing">NONE</div>
          <div class="amp" onclick="setAmp(0,1)" id="amp1-1" title="Force ON/OFF state 1">FORCE 1</div>
          <div class="amp" onclick="setAmp(0,2)" id="amp1-2" title="Force ON/OFF state 2">FORCE 2</div>
        </div></div>
      <div class="amp-row"><div class="lbl">#2</div>
        <div class="amp-sel">
          <div class="amp" onclick="setAmp(1,0)" id="amp2-0">NONE</div>
          <div class="amp" onclick="setAmp(1,1)" id="amp2-1">FORCE 1</div>
          <div class="amp" onclick="setAmp(1,2)" id="amp2-2">FORCE 2</div>
        </div></div>
      <div class="amp-row"><div class="lbl">#3</div>
        <div class="amp-sel">
          <div class="amp" onclick="setAmp(2,0)" id="amp3-0">NONE</div>
          <div class="amp" onclick="setAmp(2,1)" id="amp3-1">FORCE 1</div>
          <div class="amp" onclick="setAmp(2,2)" id="amp3-2">FORCE 2</div>
        </div></div>
      <div class="amp-row"><div class="lbl">#4</div>
        <div class="amp-sel">
          <div class="amp" onclick="setAmp(3,0)" id="amp4-0">NONE</div>
          <div class="amp" onclick="setAmp(3,1)" id="amp4-1">FORCE 1</div>
          <div class="amp" onclick="setAmp(3,2)" id="amp4-2">FORCE 2</div>
        </div></div>
    </div>

    <!-- Global Unbuffered Wiring Ties — editable + transmits on change -->
    <div class="card">
      <div class="ct">Unbuffered Wiring Ties (Global) <span class="live-pill">⚡ LIVE</span></div>
      <p style="color:#888;font-size:10px;margin-bottom:8px">
        Hardware-wide unbuffered jumpers. <b style="color:#fed7aa">These write to the
        device the moment you change a dropdown</b> — there is no Send step (single
        cmd=0x0E global record, ~512 bytes).
      </p>
      <div class="wire-row"><div class="wire-lbl">Front 1 &lt;&gt; Rear 1</div>
        <select id="tie-front_rear" onchange="saveTies()">
          <option value="0">NO</option><option value="1">YES</option>
        </select></div>
      <div class="wire-row"><div class="wire-lbl">Return 1 &lt;&gt; Return 2</div>
        <select id="tie-in1_in2" onchange="saveTies()">
          <option value="0">NO</option><option value="1">YES</option>
        </select></div>
      <div class="wire-row"><div class="wire-lbl">Return 1 &lt;&gt; Send 2</div>
        <select id="tie-in1_out2" onchange="saveTies()">
          <option value="0">NO</option><option value="1">YES</option>
        </select></div>
      <div class="wire-row"><div class="wire-lbl">Return 2 &lt;&gt; Send 3</div>
        <select id="tie-in2_out3" onchange="saveTies()">
          <option value="0">NO</option><option value="1">YES</option>
        </select></div>
      <div id="tie-status" style="font-size:10px;color:#666;margin-top:6px"></div>
    </div>

    <!-- Global Device Settings (MIDI) — editable + transmits on change -->
    <div class="card">
      <div class="ct">Global Device Settings <span class="live-pill">⚡ LIVE</span></div>
      <p style="color:#888;font-size:10px;margin-bottom:8px">
        Device-wide MIDI settings (manual: MAIN MENU → Global).
        <b style="color:#fed7aa">These write to the device the moment you change a
        value</b> — same single cmd=0x0E global record as the wiring ties.
      </p>
      <div class="wire-row"><div class="wire-lbl">MIDI Channel</div>
        <select id="gcfg-midi_channel" onchange="saveGlobalCfg()"></select></div>
      <div class="wire-row"><div class="wire-lbl">Sysex ID</div>
        <span id="gcfg-sysex_id" style="color:#9a9a9a;font-size:11px">—</span></div>
      <p style="color:#666;font-size:10px;margin-top:6px">
        The router only obeys MIDI commands (preset PC#s, loop on/off CC#71–100,
        amp/gain/trim CCs) sent on this channel. Sysex ID is read-only here.
      </p>
      <div id="gcfg-status" style="font-size:10px;color:#666;margin-top:6px"></div>
    </div>
  </div>

  <!-- Group 1 + Group 2 Loop Sequences — 16 slots each -->
  <div class="f2">
    <div class="card">
      <div class="ct">Group 1 Loop Sequence</div>
      <table class="tbl"><thead><tr>
        <th>Slot</th><th>Loop Assignment</th><th>Init State</th><th>Spill</th>
      </tr></thead><tbody id="grp1-rows"></tbody></table>
      <p style="color:#666;font-size:10px;margin-top:6px">
        Slot 1 of each group is treated as the input/source by the LR firmware
        (per manual p.17 "GTR in" convention) and always loads as bypassed on
        the device, regardless of init state here. Press the slot-1 button on
        the device to activate it after a preset change.
      </p>
    </div>
    <div class="card">
      <div class="ct">Group 2 Loop Sequence</div>
      <table class="tbl"><thead><tr>
        <th>Slot</th><th>Loop Assignment</th><th>Init State</th><th>Spill</th>
      </tr></thead><tbody id="grp2-rows"></tbody></table>
      <p style="color:#666;font-size:10px;margin-top:6px">
        Same slot-1 firmware behaviour as Group 1.
      </p>
    </div>
  </div>

  <!-- Connection + Backup/Restore + Names, each its own card -->
  <div class="card">
    <div class="ct">USB Direct Connection</div>
    <div class="fg" style="margin-top:4px">
      <button class="btn g" onclick="connectUSB()">⚡ Connect</button>
      <span id="midi-status" style="color:#666;font-size:10px;margin-left:8px"></span>
    </div>
    <p style="color:#666;font-size:10px;margin-top:8px">
      One USB cable — the Router shows up as <code>/dev/cu.usbserial-*</code> (FTDI PID 0x6015).
      Connect reads all 256 presets live and enables Send. If a connect returns nothing,
      press <b style="color:#999">[sel]</b> on the device to return to its normal preset screen.
    </p>
  </div>

  <div class="card">
    <div class="ct">Backup &amp; Restore</div>
    <p style="color:#666;font-size:10px;margin-bottom:8px">
      Connect already pulls the live device. Load a saved <b>.syx</b> backup to view it —
      and then, if you want it back on the hardware, <b>🔄 Restore .syx</b> writes every
      record from that backup to the device.
      <br><b>Edit offline?</b> Use 💾 Save / 📂 Open (JSON) to keep your work, then
      <b>⇈ Push Config</b> to write the staged (●) presets to the Router.
    </p>
    <div class="fg">
      <button class="btn g" onclick="document.getElementById('fi-syx').click()">📂 Load .syx…</button>
      <button class="btn g" onclick="pushConfig()">⇈ Push Config to LR</button>
      <button class="btn r" id="btn-restore" onclick="restoreAll()">🔄 Restore .syx to LR</button>
      <button class="btn"   onclick="clearDump()">🗑 Clear</button>
    </div>
    <div id="syx-status" style="font-size:10px;color:#666;margin-top:6px"></div>
  </div>

  <div class="card">
    <div class="ct">Global Names · Preset Names / Return / Send Channels</div>
    <label>Preset Names (256)</label>
    <div id="ng-preset" class="name-grid"></div>
    <label>Input / Return Names (16)</label>
    <div id="ng-chan" class="name-grid"></div>
    <label>Output / Send Names (16)</label>
    <div id="ng-out" class="name-grid"></div>
    <button class="btn g" onclick="saveNames()" style="margin-top:6px">💾 Save Names</button>
  </div>
</div>

<!-- ============================================================================
     Trim panel — 16 vertical faders (ch 1-2 hardware-disabled per manual)
============================================================================ -->
<div id="pnl-trim" class="pv">
  <div class="mixer">
    <div class="mx-title">RETURN (input) TRIM  ·  Channels 3–16</div>
    <div class="mx-legend">Channels 1–2 have no trim hardware (their faders are disabled).
      Scale: <b>top = 0 (unity, no change)</b>, <b>bottom = 33 (mute)</b> — higher = more attenuation.</div>
    <div class="mx-strips" id="trim-strips"></div>
    <div class="fg" style="justify-content:center;margin-top:16px;gap:12px">
      <button class="btn"   onclick="discardEdits()">↺ Revert</button>
      <button class="btn g" onclick="sendPreset()">⬆ Send to LR</button>
      <span id="unsaved-trim" style="color:#ffcc00;font-weight:bold"></span>
    </div>
  </div>
</div>

<!-- ============================================================================
     Gain panel — 8 vertical faders for ch 7-14 only (hardware limit)
============================================================================ -->
<div id="pnl-gain" class="pv">
  <div class="mixer">
    <div class="mx-title">SEND (output) GAIN  ·  Channels 7–14</div>
    <div class="mx-legend">Only Sends 7–14 have gain stages — other channels have no gain hardware.
      Stored range 0–127 (default 127).</div>
    <div class="mx-strips" id="gain-strips"></div>
    <div class="fg" style="justify-content:center;margin-top:16px;gap:12px">
      <button class="btn"   onclick="discardEdits()">↺ Revert</button>
      <button class="btn g" onclick="sendPreset()">⬆ Send to LR</button>
      <span id="unsaved-gain" style="color:#ffcc00;font-weight:bold"></span>
    </div>
  </div>
</div>

<!-- ============================================================================
     Routes panel — patch bay with jacks + cables
============================================================================ -->
<div id="pnl-routes" class="pv" style="padding:0;display:none;flex-direction:column">
  <div class="cbar">
    <button class="cbt" onclick="clearAll()">Clear All</button>
    <button class="cbt" onclick="make1to1()">1:1</button>
    <button class="cbt" onclick="copyConns()">Copy</button>
    <button class="cbt" onclick="pasteConns()">Paste</button>
    <button class="cbt" onclick="discardEdits()" title="Revert to last loaded values">↺ Revert</button>
    <div style="flex:1"></div>
    <span id="unsaved" style="color:#ffcc00;font-weight:bold"></span>
    <button class="cbt g" onclick="sendPreset()">⬆ Send to LR</button>
  </div>
  <div class="route-wrap">
    <div class="route-area" id="rarea">
      <svg id="rsvg" xmlns="http://www.w3.org/2000/svg"></svg>
      <div class="jcol" id="jleft"><div class="jch">← INPUTS / RETURNS</div></div>
      <div class="midcvs"></div>
      <div class="jcol rc" id="jright"><div class="jch" style="text-align:right">OUTPUTS / SENDS →</div></div>
    </div>
    <div class="sbar">
      <div>Preset: <span class="sv" id="sb-p">—</span></div>
      <div>Active outs: <span class="sv" id="sb-a">0</span></div>
      <div>Connections: <span class="sv" id="sb-c">0</span></div>
      <div style="flex:1"></div>
      <div id="sb-msg" style="color:#555">Drag INPUT → OUTPUT to connect · click cable to remove</div>
    </div>
  </div>
</div>

<!-- ============================================================================
     Define Loops panel — 30 loop definitions with name/nick/spill/channel
============================================================================ -->
<div id="pnl-loopdefs" class="pv">
  <div class="card">
    <div class="ct">Loop Definitions (30)</div>
    <p style="color:#888;font-size:10px;margin-bottom:10px">
      Each definition pairs a SEND (output) with a RETURN (input) channel. On
      the A-16 firmware the Send and Return channels are linked — editing one
      auto-updates the other. Spill keeps the loop's audio flowing when the
      slot is bypassed in a group.
    </p>
    <div class="src-toggle" id="aux-src-toggle">
      <span class="src-lbl">Source:</span>
      <button class="srcb act" id="srcb-live"  onclick="setAuxSource('live')">● Live device</button>
      <button class="srcb"     id="srcb-ref"   onclick="setAuxSource('reference')">○ Capture-time</button>
      <span class="src-note">also applies to wiring ties</span>
    </div>
    <table class="tbl" id="loopdefs-tbl">
      <thead><tr>
        <th>#</th><th>Full Name (14)</th><th>Nick (8)</th>
        <th>Channel</th><th>Spill</th><th style="width:80px">Send</th>
      </tr></thead>
      <tbody id="loopdefs-rows"></tbody>
    </table>
  </div>
</div>

<!-- ============================================================================
     Log panel
============================================================================ -->
<div id="pnl-log" class="pv">
  <div class="card">
    <div class="ct">Activity Log
      <button class="btn" style="padding:1px 6px;margin-left:8px" onclick="clearLog()">Clear</button>
    </div>
    <div id="logw" class="logw"></div>
  </div>
</div>

</div><!-- main -->
</div><!-- body -->

<script>
// ── CSRF: fetch a per-session token and attach it to every local POST ──────────
// Must run before any state-changing fetch. Reads stay open; writes carry the token.
window.__csrf = null;
window.__csrfReady = fetch('/api/csrf').then(r=>r.json())
  .then(j=>{ window.__csrf = j.token; }).catch(()=>{});
(function(){
  const _f = window.fetch.bind(window);
  window.fetch = async function(url, opts={}){
    const method = (opts.method||'GET').toUpperCase();
    const local = typeof url==='string' &&
      (url.startsWith('/') || url.startsWith(window.location.origin + '/')
       || url === window.location.origin);
    if(method!=='GET' && method!=='HEAD' && local){
      if(!window.__csrf) await window.__csrfReady;     // ensure token before first write
      opts.headers = Object.assign({}, opts.headers, {'X-CSRF-Token': window.__csrf});
    }
    return _f(url, opts);
  };
})();

// ── In-page modal + toast (replace native confirm()/alert(), which freeze the
//    JS event loop + Socket.IO heartbeat — dangerous during a serial write) ─────
(function () {
  if (window.uiConfirm) return;
  const css = `
  .ui-modal-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.6);display:flex;
    align-items:center;justify-content:center;z-index:9999;font-family:inherit}
  .ui-modal{background:#1c1c1c;border:1px solid #3a3a3a;border-radius:8px;min-width:320px;
    max-width:460px;box-shadow:0 12px 40px rgba(0,0,0,.5);overflow:hidden}
  .ui-modal-body{padding:20px 22px;color:#d8d8d8;font-size:14px;line-height:1.5}
  .ui-modal-title{font-weight:600;color:#fff;margin-bottom:8px;font-size:15px}
  .ui-modal-actions{display:flex;gap:10px;justify-content:flex-end;padding:14px 18px;
    background:#161616;border-top:1px solid #2a2a2a}
  .ui-btn{padding:8px 16px;border-radius:6px;border:1px solid #3a3a3a;background:#2a2a2a;
    color:#ddd;cursor:pointer;font-size:13px;font-family:inherit}
  .ui-btn:hover{background:#333}
  .ui-btn-primary{background:#2563eb;border-color:#2563eb;color:#fff}
  .ui-btn-primary:hover{background:#1d4ed8}
  .ui-btn-danger{background:#b91c1c;border-color:#b91c1c;color:#fff}
  .ui-btn-danger:hover{background:#991b1b}
  .ui-toast-wrap{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);z-index:9998;
    display:flex;flex-direction:column;gap:8px;align-items:center}
  .ui-toast{background:#222;border:1px solid #3a3a3a;color:#eee;padding:11px 18px;
    border-radius:6px;font-size:13px;font-family:inherit;box-shadow:0 6px 20px rgba(0,0,0,.4);max-width:80vw}
  .ui-toast.err{border-color:#b91c1c} .ui-toast.ok{border-color:#15803d}`;
  const style = document.createElement('style'); style.textContent = css; document.head.appendChild(style);
  let toastWrap;
  window.uiToast = function (msg, kind='', ms=3200) {
    if (!toastWrap) { toastWrap = document.createElement('div'); toastWrap.className='ui-toast-wrap'; document.body.appendChild(toastWrap); }
    const t = document.createElement('div'); t.className = 'ui-toast'+(kind?' '+kind:''); t.textContent = String(msg);
    toastWrap.appendChild(t);
    setTimeout(()=>{ t.style.transition='opacity .25s'; t.style.opacity='0'; setTimeout(()=>t.remove(),260); }, ms);
  };
  window.uiConfirm = function (msg, opts={}) {
    return new Promise((resolve)=>{
      const b = document.createElement('div'); b.className='ui-modal-backdrop';
      const danger = !!opts.danger;
      b.innerHTML = `<div class="ui-modal" role="dialog" aria-modal="true">
        <div class="ui-modal-body">${opts.title?'<div class="ui-modal-title"></div>':''}<div class="ui-modal-msg"></div></div>
        <div class="ui-modal-actions"><button class="ui-btn ui-cancel"></button>
        <button class="ui-btn ${danger?'ui-btn-danger':'ui-btn-primary'} ui-ok"></button></div></div>`;
      if (opts.title) b.querySelector('.ui-modal-title').textContent = opts.title;
      b.querySelector('.ui-modal-msg').textContent = String(msg);
      b.querySelector('.ui-cancel').textContent = opts.cancelText || 'Cancel';
      b.querySelector('.ui-ok').textContent = opts.okText || 'OK';
      function close(v){ document.removeEventListener('keydown', onKey); b.remove(); resolve(v); }
      function onKey(e){ if(e.key==='Escape') close(false); if(e.key==='Enter') close(true); }
      b.querySelector('.ui-ok').addEventListener('click', ()=>close(true));
      b.querySelector('.ui-cancel').addEventListener('click', ()=>close(false));
      b.addEventListener('click', e=>{ if(e.target===b) close(false); });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(b); b.querySelector('.ui-ok').focus();
    });
  };
})();

function escHtml(s){
  return String(s ?? '').replace(/[&<>"']/g, c => (
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

const sock = io();
let preset = 0;                // current preset index 0-255
let conns  = [];               // [{in_ch,out_ch,color}]
let copied = null;
let drag   = null;
let midiOK = false;
let names  = {preset:Array.from({length:256},(_,i)=>'Preset '+(i+1)),
              chan:['GTR IN',...Array.from({length:15},(_,i)=>'Return '+(i+2))],
              out:Array.from({length:16},(_,i)=>'Send '+(i+1))};

// Per-preset fields (loaded from /api/preset/<idx>)
let pstate = {
  name_full:'', name_nick:'', mode:'loop',
  trim: Array(16).fill(0),
  gains: Array(16).fill(127),
  amps: Array(4).fill(0),
  loaded:false
};
// In-memory cache of unsaved edits per preset: { idx -> {conns, pstate} }
// Persists when user navigates between preset tabs.
let dirtyCache = {};
// Per-preset snapshot of the state EXACTLY as last read from / written to the
// device. The dirty ● is a pure function of (current snapshot != pristine), so
// it can never get stuck and never false-fires on a plain load. Set only on the
// fresh-from-device path in loadPreset() and after a successful Send.
let pristineCache = {};

function snapEqual(a, b){
  return !!a && !!b && JSON.stringify(a) === JSON.stringify(b);
}

function emptyLoopGroup(){
  return Array.from({length:16},()=>({loop:0,init:'on'}));
}

function snapshotCurrent(){
  // Capture any text inputs back into pstate before stashing
  const nm = document.getElementById('pp-name');
  const nk = document.getElementById('pp-nick');
  const md = document.getElementById('pp-mode');
  if(nm) pstate.name_full = nm.value;
  if(nk) pstate.name_nick = nk.value;
  if(md) pstate.mode      = md.value;
  return {
    conns: conns.map(c=>({in_ch:c.in_ch, out_ch:c.out_ch, color:c.color})),
    pstate: JSON.parse(JSON.stringify(pstate))
  };
}

const COLORS=['#00cc44','#ff6600','#4488ff','#ffcc00','#cc44cc','#00cccc',
              '#ff4444','#88cc00','#ff88cc','#8888ff','#ccaa00','#00aa88',
              '#ff8800','#8844cc','#44aacc','#cc8844'];

// ── Socket ────────────────────────────────────────────────────────────────────
sock.on('rx', d => {
  msg(`RX preset ${d.preset+1}`,'#ffcc00',3000);
  if(d.preset === preset) setTimeout(loadPreset,300);
  refreshLog();
});

sock.on('restore_progress', d => {
  if(d.phase === 'start'){
    showBanner(`⏳ Restoring all — 0 / ${d.total} messages…`, '#ffcc00');
  } else if(d.phase === 'progress'){
    const pct = Math.round(d.sent * 100 / d.total);
    showBanner(`⏳ Restoring all — ${d.sent} / ${d.total} (${pct}%)`, '#ffcc00');
  } else if(d.phase === 'done'){
    showBanner(`✓ Restore complete — ${d.sent} messages sent to device`,
               '#44cc44', 6000);
    // Discard any stale in-memory edits and re-sync the view with the
    // (now-restored) server state
    dirtyCache = {};
    // Reload preset names from the server's immutable dump
    fetch('/api/names').then(r=>r.json()).then(n=>{
      if(n.preset && n.preset.length) names.preset=n.preset;
      if(n.chan   && n.chan.length)   names.chan  =n.chan;
      if(n.out    && n.out.length)    names.out   =n.out;
      buildTabs(); buildNameInputs(); loadPreset();
    });
  } else if(d.phase === 'error'){
    showBanner(`✗ Restore failed: ${d.error||'unknown'}`, '#cc4444', 8000);
  }
});

// ── Init ──────────────────────────────────────────────────────────────────────
async function init() {
  // Load names from server
  try {
    const n = await fetch('/api/names').then(r=>r.json());
    if(n.preset && n.preset.length) names.preset = n.preset;
    if(n.chan   && n.chan.length)   names.chan    = n.chan;
    if(n.out    && n.out.length)    names.out     = n.out;
  } catch(e) {}

  // Load loop definitions if a dump is already in the server's memory
  try {
    const l = await fetch('/api/loopdefs').then(r=>r.json());
    if(l.loopdefs && l.loopdefs.length) loopdefs = l.loopdefs;
  } catch(e) {}

  // Populate global tie + device-setting dropdowns from any loaded dump
  await loadTies();
  await loadGlobalCfg();

  buildTabs();
  buildNameInputs();
  await usbStatus();
  await refreshConnState();     // badge reflects real server state on load (T03)
  await loadPreset();
  installShortcuts();
  showRiskBannerIfNeeded();
  setInterval(refreshLog, 6000);
  setInterval(refreshConnState, 5000);   // keep badge honest (e.g. cable pulled)
}

// ── Panels ────────────────────────────────────────────────────────────────────
function showPanel(name) {
  const panels = ['routes','settings','log','trim','gain','loopdefs','device'];
  panels.forEach(p => {
    const pnl = document.getElementById('pnl-'+p);
    const sbt = document.getElementById('sb-'+p);
    if(pnl){ pnl.classList.remove('act'); pnl.style.display='none'; }
    if(sbt) sbt.classList.remove('act');
  });
  const target = document.getElementById('pnl-'+name);
  const sbTarget = document.getElementById('sb-'+name);
  if(target){
    target.classList.add('act');
    if(name==='routes')       target.style.display='flex';
    else if(name==='trim'||name==='gain') target.style.display='flex';
    else                      target.style.display='block';
  }
  if(sbTarget) sbTarget.classList.add('act');
  // Auto-refresh ports when Settings opens (catches hot-plugged devices)
  if(name==='settings') usbStatus();
  // Redraw cables when Routes opens (SVG needs visible container)
  if(name==='routes') setTimeout(drawCables, 30);
  // Re-render mixers when opening Trim/Gain (fader heights may need layout)
  if(name==='trim') renderMixer('trim');
  if(name==='gain') renderMixer('gain');
  if(name==='loopdefs') renderLoopDefsPanel();
  if(name==='device') renderDevice();
}

function scrollToCard(id){
  // After showPanel changes display, wait a tick for layout to settle then scroll
  setTimeout(()=>{
    const el = document.getElementById(id);
    if(el) el.scrollIntoView({behavior:'smooth', block:'start'});
  }, 30);
}

// ── Preset tabs ───────────────────────────────────────────────────────────────
function buildTabs() {
  // Rows live in their own container so the sticky header + search box persist
  // across rebuilds (and keep focus/filter while you edit).
  const c = document.getElementById('ptab-rows');
  if(!c) return;
  c.innerHTML = '';
  let active = null;
  for(let i=0;i<256;i++){
    const b = document.createElement('div');
    const dirty = !!dirtyCache[i];
    const name = names.preset[i] || ('P'+(i+1));
    b.className = 'ptab' + (i===preset?' act':'') + (dirty?' dirty':'');
    b.dataset.idx = i+1;                     // 1..256, for the filter
    b.dataset.name = name;
    b.dataset.nick = (pstate && i===preset ? (pstate.name_nick||'') : '');
    b.textContent = (dirty?'● ':'')
      + (i+1).toString().padStart(3,'0') + ' ' + name;
    b.onclick = (()=>{const idx=i; return ()=>switchPreset(idx);})();
    c.appendChild(b);
    if(i===preset) active = b;
  }
  applyPresetFilter();                       // re-apply any active filter
  if(active) active.scrollIntoView({block:'nearest'});
  updateDisp();
}

// Type-to-filter the 256-row rail by number / full name / nick.
function applyPresetFilter(){
  const box = document.getElementById('preset-search');
  const needle = (box ? box.value : '').trim().toLowerCase();
  document.querySelectorAll('#ptab-rows .ptab').forEach(r=>{
    const hay = [r.dataset.idx, ('00'+r.dataset.idx).slice(-3),
                 (r.dataset.name||'').toLowerCase(), (r.dataset.nick||'').toLowerCase()].join(' ');
    r.style.display = (!needle || hay.includes(needle)) ? '' : 'none';
  });
}
function presetSearchKey(e){
  if(e.key==='Escape'){ e.target.value=''; applyPresetFilter(); e.target.blur(); }
  if(e.key==='Enter'){
    const n = parseInt(e.target.value, 10);
    if(!isNaN(n) && n>=1 && n<=256){ switchPreset(n-1); }
    else { const first=document.querySelector('#ptab-rows .ptab:not([style*="display: none"])');
           if(first) first.click(); }
  }
}
function focusPresetSearch(){ const b=document.getElementById('preset-search'); if(b){ b.focus(); b.select(); } }

// One-time hardware-risk disclaimer (dismissed state persists in localStorage).
function showRiskBannerIfNeeded(){
  try{ if(localStorage.getItem('famc_risk_ack')==='1') return; }catch(e){}
  const el=document.getElementById('risk-banner'); if(el) el.style.display='flex';
}
function dismissRisk(){
  try{ localStorage.setItem('famc_risk_ack','1'); }catch(e){}
  const el=document.getElementById('risk-banner'); if(el) el.style.display='none';
}

// ── Keyboard shortcuts (ignored while typing in a field) ───────────────────────
function installShortcuts(){
  function typingInField(e){
    const t=e.target, tag=(t&&t.tagName||'').toLowerCase();
    return tag==='input'||tag==='textarea'||tag==='select'||(t&&t.isContentEditable);
  }
  document.addEventListener('keydown', async (e)=>{
    const mod = e.metaKey || e.ctrlKey;
    if(mod && (e.key==='s'||e.key==='S')){ e.preventDefault(); saveJSON(); return; }
    if(mod && e.key==='Enter'){
      e.preventDefault();
      if(await uiConfirm('Send the current preset to the device?',{okText:'Send'})) sendPreset();
      return;
    }
    if(typingInField(e)) return;
    switch(e.key){
      case 'ArrowUp': case '[':   e.preventDefault(); switchPreset(Math.max(0, preset-1)); break;
      case 'ArrowDown': case ']': e.preventDefault(); switchPreset(Math.min(255, preset+1)); break;
      case '/':                   e.preventDefault(); focusPresetSearch(); break;
    }
  });
}

function switchPreset(idx){
  if(idx === preset) return;
  // Stash the outgoing preset's state ONLY if it genuinely differs from the
  // pristine baseline — otherwise leaving an untouched preset would falsely
  // mark it dirty. (This was the root cause of the stuck/false ● dots.)
  const snap = snapshotCurrent();
  if(pristineCache[preset] && snapEqual(snap, pristineCache[preset])){
    delete dirtyCache[preset];
  } else if(pristineCache[preset]){
    dirtyCache[preset] = snap;
  }
  preset = idx;
  buildTabs();
  loadPreset();
  updateDisp();
}

function updateDisp(){
  const num = (preset+1).toString().padStart(3,'0');
  const full = (pstate.name_full || names.preset[preset] || 'Preset '+(preset+1));
  const nick = (pstate.name_nick || '');
  const lcdNum = document.getElementById('d-num');
  const lcdName = document.getElementById('d-name');
  const sbP = document.getElementById('sb-p');
  const piNum = document.getElementById('pi-num');
  const piBig = document.getElementById('pi-big');
  const modeInd = document.getElementById('mode-indicator');
  if(lcdNum) lcdNum.textContent = num;
  // LCD shows two lines: [ full ] / [ nick ] (matching device style)
  if(lcdName){
    lcdName.textContent = `[${full.padEnd(14,' ').slice(0,14)}]\n[${nick.padEnd(8,' ').slice(0,8)}]`;
  }
  if(sbP) sbP.textContent = full;
  if(piNum) piNum.textContent = num;
  if(piBig) piBig.textContent = num;
  if(modeInd){
    const labels = {loop:'Loop / Switcher', route:'Mix / Route',
                    fade:'Fade Mute', hard:'Hard Mute', unknown:'(not decoded)'};
    modeInd.textContent = 'Mode: ' + (labels[pstate.mode] || '—');
  }
}

// ── Connection badge — rendered ONLY from the server's conn_state (single source
//    of truth). Never set #conn-lbl/#led/#dump-status from anywhere else. ────────
function renderConnState(s){
  s = s || {};
  midiOK = !!s.connected;
  const led  = document.getElementById('led');
  const lbl  = document.getElementById('conn-lbl');
  const dump = document.getElementById('dump-status');
  if(led)  led.className = 'led' + (s.connected ? ' on' : '');
  if(lbl){
    lbl.textContent = s.connected ? ('connected — ' + (s.port||'').split('/').pop()) : 'not connected';
    lbl.style.color = s.connected ? '#44cc44' : '#556655';
  }
  if(dump){
    dump.textContent = s.loaded
      ? (s.presets + ' presets · ' + (s.source==='live' ? 'live' : 'capture-time'))
      : 'no dump loaded';
  }
  // Restore is only meaningful once a .syx backup has been explicitly loaded — after a
  // plain Connect the loaded packets are the bundled write-base, not the device's state.
  const armed = !!s.restore_src;
  for(const id of ['tb-restore','btn-restore']){
    const el=document.getElementById(id);
    if(!el) continue;
    el.style.opacity = armed ? '' : '.4';
    el.style.cursor  = armed ? '' : 'not-allowed';
    el.style.pointerEvents = armed ? '' : 'none';
    el.title = armed
      ? `DESTRUCTIVE: write every record from "${s.restore_src}" to the device`
      : 'Load a .syx backup first — this writes that backup over every record on the device';
  }
}
sock.on('conn_state', renderConnState);
async function refreshConnState(){
  try{ renderConnState(await fetch('/api/state').then(r=>r.json())); }catch(e){}
}

// ── USB connection ────────────────────────────────────────────────────────────
async function usbStatus(){
  const d = await fetch('/api/ports').then(r=>r.json());
  const statusEl = document.getElementById('midi-status');
  if(statusEl){
    const dev = (d.out && d.out.length) ? d.out[0] : null;
    statusEl.textContent = dev ? ('USB device: '+(dev.name||'Liquid Router'))
                               : 'No USB device — plug in the Router (FTDI PID 0x6015)';
    statusEl.style.color = dev ? '#44cc44' : '#cc8844';
  }
}

async function connectUSB(){
  document.getElementById('conn-lbl').textContent='connecting…';
  const r=await fetch('/api/connect',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({})}).then(r=>r.json());
  midiOK=r.out!==false;
  // The server emits conn_state; reflect it now too (covers the immediate render).
  await refreshConnState();
  if(midiOK){
    // USB connect also pulled & decoded the whole dump — refresh names, tabs, preset.
    try{
      const n=await fetch('/api/names').then(r=>r.json());
      if(n.preset && n.preset.length) names.preset=n.preset;
      buildTabs(); buildNameInputs();
    }catch(e){}
    dirtyCache={}; pristineCache={};   // fresh device read — reset baselines
    // Connect re-pulled live loop-defs + ties; refresh them and the source toggle.
    try{
      const l=await fetch('/api/loopdefs').then(r=>r.json());
      if(l.loopdefs && l.loopdefs.length) loopdefs=l.loopdefs;
      renderLoopDefsPanel();
    }catch(e){}
    await loadTies();
    await loadGlobalCfg();
    await refreshAuxSourceUI();
    await loadPreset();
    if(typeof msg==='function') msg('✓ Read '+(r.loaded||0)+' presets over USB','#44cc44',3000);
  } else {
    uiToast('USB connect failed: '+(r.error||'unknown')+
          ' — check the Router is plugged in, powered on, and on its normal screen (press [sel] to exit Editor Mode).',
          'err', 7000);
  }
  refreshLog();
}

// ── Load preset ───────────────────────────────────────────────────────────────
async function loadPreset(){
  // If this preset has unsaved edits in the dirty cache, restore them
  // instead of re-fetching from the server (which would clobber them).
  if(dirtyCache[preset]){
    const snap = dirtyCache[preset];
    conns = snap.conns.map(c=>({...c}));
    pstate = JSON.parse(JSON.stringify(snap.pstate));
    renderProps();
    buildJacks();
    document.getElementById('sb-c').textContent=conns.length;
    document.getElementById('sb-a').textContent=new Set(conns.map(c=>c.out_ch)).size;
    msg('⚠ Unsaved edits restored','#ffcc00',2500);
    updateDisp();
    return;
  }

  const d=await fetch('/api/preset/'+preset).then(r=>r.json());
  const c=d.connections||[];
  conns=c.map(c2=>({in_ch:c2[0],out_ch:c2[1],color:COLORS[(c2[0]-1)%COLORS.length]}));

  // Populate preset-properties state
  const emptyGroup = Array.from({length:16},()=>({loop:0,init:'on'}));
  pstate = {
    name_full: d.name_full || '',
    name_nick: d.name_nick || '',
    mode:      d.mode || 'loop',
    trim:      (d.trim  && d.trim.length===16)  ? d.trim.slice()  : Array(16).fill(0),
    gains:     (d.gains && d.gains.length===16) ? d.gains.slice() : Array(16).fill(127),
    amps:      (d.amps  && d.amps.length===4)   ? d.amps.slice()  : Array(4).fill(0),
    loop_g1:   (d.loop_g1 && d.loop_g1.length===16) ? d.loop_g1.map(s=>({...s})) : emptyGroup.map(s=>({...s})),
    loop_g2:   (d.loop_g2 && d.loop_g2.length===16) ? d.loop_g2.map(s=>({...s})) : emptyGroup.map(s=>({...s})),
    loaded:    !!d.loaded
  };
  // Sync cached editor name from decoded sysex name if available
  if(pstate.loaded && pstate.name_full){ names.preset[preset] = pstate.name_full; }
  // Fresh server data is now authoritative for this preset — drop any stale
  // dirty snapshot so a later Send can't push a desynced (e.g. post-reconnect) value.
  delete dirtyCache[preset];
  renderProps();

  buildJacks();
  document.getElementById('sb-c').textContent=conns.length;
  document.getElementById('sb-a').textContent=new Set(conns.map(c=>c.out_ch)).size;
  document.getElementById('unsaved').textContent='';
  // Capture the pristine baseline now that the UI reflects the device's values.
  pristineCache[preset] = snapshotCurrent();
  updateDisp();
}

// ── Preset properties UI ──────────────────────────────────────────────────────
// Hardware manual constraints:
//   Trim pots are physical on channels 3..16 only (ch 1-2 have none)
//   Gain pots are physical on channels 7..14 only (ch 1-6, 15-16 have none)
// We render faders for every channel but disable the ones that have no
// corresponding hardware knob (their values have no effect).
const TRIM_CHANS = [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16];
const TRIM_HW_CHANS = new Set([3,4,5,6,7,8,9,10,11,12,13,14,15,16]);
const GAIN_HW_CHANS = [7,8,9,10,11,12,13,14];

function renderProps(){
  const nmEl = document.getElementById('pp-name');
  const nkEl = document.getElementById('pp-nick');
  const mdEl = document.getElementById('pp-mode');
  if(nmEl) nmEl.value = pstate.name_full;
  if(nkEl) nkEl.value = pstate.name_nick;
  if(mdEl) mdEl.value = pstate.mode;
  renderAmpButtons();
  renderLoopGroups();
  renderMixer('trim');
  renderMixer('gain');
  renderDevice();
}

function renderAmpButtons(){
  // Four rows, each with 3 exclusive selection buttons (NONE / FORCE 1 / FORCE 2)
  [0,1,2,3].forEach(i=>{
    const val = pstate.amps[i] | 0;
    for(let v=0; v<3; v++){
      const btn = document.getElementById(`amp${i+1}-${v}`);
      if(btn) btn.classList.toggle('on', val === v);
    }
  });
}

function setAmp(i, v){
  pstate.amps[i] = v | 0;
  renderAmpButtons();
  markDirty();
}

// Cache of 30 loop definitions (decoded from global section of loaded dump)
let loopdefs = [];

function loopOptionsHtml(selected){
  // <option> list for a loop dropdown: DISABLE + 30 loops with their names
  let h = `<option value="0"${selected===0?' selected':''}>DISABLE</option>`;
  for(let i=1; i<=30; i++){
    const name = (loopdefs[i-1] && loopdefs[i-1].full_name) || `Loop #${i.toString().padStart(3,'0')}`;
    h += `<option value="${i}"${selected===i?' selected':''}>${i.toString().padStart(2,'0')}|${escHtml(name)}</option>`;
  }
  return h;
}

function renderLoopGroups(){
  [['grp1-rows','loop_g1'], ['grp2-rows','loop_g2']].forEach(([id, key])=>{
    const tb = document.getElementById(id);
    if(!tb) return;
    tb.innerHTML = '';
    const slots = pstate[key] || [];
    slots.forEach((slot, idx)=>{
      const s = idx + 1;
      const loop = slot.loop | 0;
      const init = slot.init || 'on';
      const spill = (loop > 0 && loopdefs[loop-1]) ? loopdefs[loop-1].spill : false;
      const canSpill = (loop > 0);  // only meaningful for assigned slots
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${s.toString().padStart(2,'0')}</td>
        <td><select onchange="setLoopSlot('${key}',${idx},'loop',this.value)">
          ${loopOptionsHtml(loop)}
        </select></td>
        <td><select onchange="setLoopSlot('${key}',${idx},'init',this.value)">
          <option value="on"${init==='on'?' selected':''}>ON</option>
          <option value="off"${init==='off'?' selected':''}>OFF</option>
        </select></td>
        <td>${canSpill ? `<select onchange="setSlotSpill(${loop},this.value)"
               title="Spill is per-loop-def; changing here updates the loop definition (auto-sent to device).">
            <option value="0"${!spill?' selected':''}>NO</option>
            <option value="1"${spill?' selected':''}>YES</option>
          </select>`
          : `<span class="st-off">—</span>`}</td>`;
      tb.appendChild(tr);
    });
  });
}

function setLoopSlot(groupKey, idx, field, value){
  if(!pstate[groupKey]) return;
  if(field === 'loop') pstate[groupKey][idx].loop = parseInt(value, 10) | 0;
  if(field === 'init') pstate[groupKey][idx].init = (value === 'off') ? 'off' : 'on';
  markDirty();
  renderLoopGroups();   // Refresh the Spill column in case loop changed
}

async function setSlotSpill(loopNum, value){
  // Spill is a property of the Loop Definition (shared across all presets).
  // Update the loop def and immediately transmit it so the device stays
  // in sync — this is the same behaviour as editing Spill in the Loops panel.
  if(!midiOK){
    uiToast('Connect to the Router first — click Connect.','err');
    renderLoopGroups();  // revert the UI change
    return;
  }
  const idx = loopNum - 1;
  const ld = loopdefs[idx];
  if(!ld){ renderLoopGroups(); return; }
  const spill = value === '1';
  const body = {
    idx: idx,
    full_name: ld.full_name,
    nick_name: ld.nick_name,
    channel: ld.channel,
    spill: spill
  };
  const r = await fetch('/api/write_loopdef', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)}).then(r=>r.json());
  if(r.ok){
    if(r.loopdef) loopdefs[idx] = r.loopdef;
    showBanner(`✓ Loop #${loopNum.toString().padStart(2,'0')} spill → ${spill?'YES':'NO'}`,'#44cc44',2500);
    renderLoopGroups();
    renderLoopDefsPanel();
  } else {
    uiToast('Spill update failed: ' + (r.error||'unknown'),'err');
    renderLoopGroups();
  }
  refreshLog();
}

// ── Loop-definition panel ──────────────────────────────────────────────────────
function renderLoopDefsPanel(){
  refreshAuxSourceUI();
  const tb = document.getElementById('loopdefs-rows');
  if(!tb) return;
  tb.innerHTML = '';
  if(!loopdefs.length){
    const tr = document.createElement('tr');
    tr.innerHTML = `<td colspan="6" style="text-align:center;color:#888;padding:20px">
      No dump loaded. Load a .syx file to see loop definitions.</td>`;
    tb.appendChild(tr);
    return;
  }
  loopdefs.forEach((ld, idx)=>{
    const num = (idx+1).toString().padStart(2,'0');
    let chanOpts = '';
    for(let c=1; c<=16; c++){
      chanOpts += `<option value="${c}"${ld.channel===c?' selected':''}>${c.toString().padStart(2,'0')}</option>`;
    }
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td>${num}</td>
      <td><input type="text" id="ld-name-${idx}" value="${escHtml(ld.full_name||'')}" maxlength="14" style="width:100%"></td>
      <td><input type="text" id="ld-nick-${idx}" value="${escHtml(ld.nick_name||'')}" maxlength="8" style="width:100%"></td>
      <td><select id="ld-chan-${idx}">${chanOpts}</select></td>
      <td><select id="ld-spill-${idx}">
        <option value="0"${!ld.spill?' selected':''}>NO</option>
        <option value="1"${ld.spill?' selected':''}>YES</option>
      </select></td>
      <td><button class="btn g" style="padding:2px 8px;font-size:9px" onclick="saveLoopDef(${idx})">SEND</button></td>`;
    tb.appendChild(tr);
  });
}

// ── Global ties (write to the device immediately, no Send) ─────────────────────
const TIE_IDS = ['tie-front_rear','tie-in1_in2','tie-in1_out2','tie-in2_out3'];
let _tiesConfirmed = false;                 // confirm only once per session
let _tiesPrev = null;                       // last-known-good values (to restore on cancel)
function _tieSnapshot(){ return TIE_IDS.map(id=>document.getElementById(id).value); }
function _tieRestore(prev){ if(prev) TIE_IDS.forEach((id,i)=>{ document.getElementById(id).value = prev[i]; }); }

async function loadTies(){
  try{
    const r = await fetch('/api/global_ties').then(r=>r.json());
    const st = document.getElementById('tie-status');
    if(!r.loaded || !r.ties){
      if(st) st.textContent = 'No dump loaded.';
      return;
    }
    const t = r.ties;
    document.getElementById('tie-front_rear').value = t.front_rear ? '1' : '0';
    document.getElementById('tie-in1_in2').value   = t.in1_in2   ? '1' : '0';
    document.getElementById('tie-in1_out2').value  = t.in1_out2  ? '1' : '0';
    document.getElementById('tie-in2_out3').value  = t.in2_out3  ? '1' : '0';
    _tiesPrev = _tieSnapshot();
    if(st) st.textContent = '';
  }catch(e){}
}

async function saveTies(){
  if(!midiOK){ uiToast('Connect to the Router first.','err'); _tieRestore(_tiesPrev); return; }
  // These write to hardware immediately — confirm the first change each session.
  if(!_tiesConfirmed){
    const ok = await uiConfirm('Wiring ties write to the device immediately (there is no '
      + 'Send step). Apply this change now?', {title:'Live change', okText:'Apply to device'});
    if(!ok){ _tieRestore(_tiesPrev); return; }
    _tiesConfirmed = true;
  }
  const cur = _tieSnapshot();
  const body = {
    ties: {
      front_rear: document.getElementById('tie-front_rear').value === '1',
      in1_in2:    document.getElementById('tie-in1_in2').value   === '1',
      in1_out2:   document.getElementById('tie-in1_out2').value  === '1',
      in2_out3:   document.getElementById('tie-in2_out3').value  === '1',
    }
  };
  const r = await fetch('/api/global_ties',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)}).then(r=>r.json());
  const st = document.getElementById('tie-status');
  if(r.ok){
    _tiesPrev = cur;                     // new known-good baseline
    if(st){ st.textContent = `✓ Ties written to device (${r.bytes} B)`; st.style.color='#44cc44'; }
    showBanner(`✓ Global ties updated (${r.bytes} B)`, '#44cc44', 2500);
  } else {
    _tieRestore(_tiesPrev);              // write failed — put the dropdown back
    if(st){ st.textContent = `✗ ${r.error||'failed'}`; st.style.color='#cc4444'; }
  }
  refreshLog();
}

// ── Global device settings (write to the device immediately, no Send) ──────────
let _gcfgConfirmed = false;                 // confirm only once per session
let _gcfgPrev = null;                       // last-known-good MIDI channel (restore on cancel/fail)

function _gcfgInitOptions(){
  const sel = document.getElementById('gcfg-midi_channel');
  if(!sel || sel.options.length) return;
  for(let ch=1; ch<=16; ch++){
    const o = document.createElement('option');
    o.value = String(ch); o.textContent = `Channel ${ch}`;
    sel.appendChild(o);
  }
}

async function loadGlobalCfg(){
  try{
    _gcfgInitOptions();
    const r = await fetch('/api/global_config').then(r=>r.json());
    const st = document.getElementById('gcfg-status');
    if(!r.loaded || !r.config){
      if(st) st.textContent = 'No dump loaded.';
      return;
    }
    document.getElementById('gcfg-midi_channel').value = String(r.config.midi_channel);
    document.getElementById('gcfg-sysex_id').textContent = String(r.config.sysex_id);
    _gcfgPrev = String(r.config.midi_channel);
    if(st) st.textContent = '';
  }catch(e){}
}

async function saveGlobalCfg(){
  const sel = document.getElementById('gcfg-midi_channel');
  if(!midiOK){ uiToast('Connect to the Router first.','err'); if(_gcfgPrev) sel.value=_gcfgPrev; return; }
  // Writes to hardware immediately — confirm the first change each session.
  if(!_gcfgConfirmed){
    const ok = await uiConfirm('Global device settings write to the device immediately (there '
      + 'is no Send step). External MIDI controllers must match the new channel. Apply now?',
      {title:'Live change', okText:'Apply to device'});
    if(!ok){ if(_gcfgPrev) sel.value=_gcfgPrev; return; }
    _gcfgConfirmed = true;
  }
  const cur = sel.value;
  const r = await fetch('/api/global_config',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({config:{midi_channel: parseInt(cur,10)}})}).then(r=>r.json());
  const st = document.getElementById('gcfg-status');
  if(r.ok){
    _gcfgPrev = cur;                     // new known-good baseline
    if(st){ st.textContent = `✓ MIDI channel written to device (${r.bytes} B)`; st.style.color='#44cc44'; }
    showBanner(`✓ Global MIDI channel set to ${cur} (${r.bytes} B)`, '#44cc44', 2500);
  } else {
    if(_gcfgPrev) sel.value = _gcfgPrev; // write failed — put the dropdown back
    if(st){ st.textContent = `✗ ${r.error||'failed'}`; st.style.color='#cc4444'; }
  }
  refreshLog();
}

// ── Device front-panel render (live mirror of current preset state) ─────────
function renderDevice(){
  const host = document.getElementById('dev-buttons');
  if(!host) return;

  // Update LCD lines — second line varies with mode
  const num = (preset+1).toString().padStart(3,'0');
  const full = (pstate.name_full || names.preset[preset] || `Preset #${num}`).padEnd(14,' ').slice(0,14);
  const nick = (pstate.name_nick || '').padEnd(8,' ').slice(0,8);
  const l1 = document.getElementById('dev-lcd-l1');
  const l2 = document.getElementById('dev-lcd-l2');
  if(l1) l1.textContent = `${num} ${full}`.slice(0,16);
  const modeLabel = {
    loop:  nick.trim().length ? `[${nick}]` : 'Loop Switch',
    route: 'Mix/Route',
    fade:  'Fade Mute',
    hard:  'Hard Mute'
  };
  if(l2) l2.textContent = modeLabel[pstate.mode] || '— Liquid Router —';

  // Build/refresh the 16 buttons (only on first call)
  if(host.children.length !== 16){
    host.innerHTML = '';
    for(let i=1; i<=16; i++){
      const b = document.createElement('div');
      b.className = 'dev-btn';
      b.id = `devbtn-${i}`;
      b.innerHTML = `<div class="num">${i}</div><span></span>`;
      host.appendChild(b);
    }
  }

  // Per-button colour rules:
  //   loop  — Group 1 = green, Group 2 = red, both = yellow; bright/dim = init
  //   route — green: ch is a destination send fed by some return
  //          red:    ch's return feeds some send
  //          orange: both
  //   fade  — pulsing dim red on every channel (mute is in progress / stable)
  //   hard  — solid dim red on every channel
  const mode = pstate.mode;
  const inG1 = new Map(), inG2 = new Map();
  if(mode === 'loop'){
    (pstate.loop_g1||[]).forEach((s, i)=>{ if(s.loop) inG1.set(i+1, s.init==='on' ? 'on':'off'); });
    (pstate.loop_g2||[]).forEach((s, i)=>{ if(s.loop) inG2.set(i+1, s.init==='on' ? 'on':'off'); });
  }

  for(let ch=1; ch<=16; ch++){
    const btn = document.getElementById(`devbtn-${ch}`);
    if(!btn) continue;
    btn.className = 'dev-btn';
    if(mode === 'loop'){
      const g1 = inG1.get(ch); const g2 = inG2.get(ch);
      if(g1 && g2)       btn.classList.add('y-on');
      else if(g1)        btn.classList.add(g1==='on' ? 'g-on':'g-off');
      else if(g2)        btn.classList.add(g2==='on' ? 'r-on':'r-off');
    } else if(mode === 'route'){
      const hasIn  = conns.some(c => c.in_ch === ch);
      const hasOut = conns.some(c => c.out_ch === ch);
      if(hasIn && hasOut) btn.classList.add('o-on');
      else if(hasOut)     btn.classList.add('g-on');
      else if(hasIn)      btn.classList.add('r-on');
    } else if(mode === 'fade'){
      btn.classList.add('mute-fade');
    } else if(mode === 'hard'){
      btn.classList.add('mute-hard');
    }
  }
}

async function saveLoopDef(idx){
  if(!midiOK){uiToast('Connect to the Router first — click Connect.','err');return;}
  const body = {
    idx: idx,
    full_name: document.getElementById('ld-name-'+idx).value,
    nick_name: document.getElementById('ld-nick-'+idx).value,
    channel:   parseInt(document.getElementById('ld-chan-'+idx).value, 10),
    spill:     document.getElementById('ld-spill-'+idx).value === '1'
  };
  const r = await fetch('/api/write_loopdef', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)}).then(r=>r.json());
  if(r.ok){
    if(r.loopdef) loopdefs[idx] = r.loopdef;
    showBanner(`✓ Loop #${(idx+1).toString().padStart(2,'0')} sent (${r.bytes}B)`,'#44cc44',3000);
    renderLoopDefsPanel();
    // Also refresh Loop Group tables — loop names may have changed
    renderLoopGroups();
  } else {
    uiToast('Failed: ' + (r.error||'unknown'),'err');
  }
  refreshLog();
}

function renderMixer(kind){
  const containerId = kind==='trim' ? 'trim-strips' : 'gain-strips';
  const container = document.getElementById(containerId);
  if(!container) return;
  const chans = kind==='trim' ? TRIM_CHANS : GAIN_HW_CHANS;
  const max = kind==='trim' ? 33 : 127;
  const def = kind==='trim' ? 0 : 127;
  const vals = kind==='trim' ? pstate.trim : pstate.gains;
  container.innerHTML = '';
  chans.forEach(ch => {
    const i = ch - 1;
    const cur = vals[i] ?? def;
    const muted = kind==='trim' && cur===33;
    const disabled = kind==='trim' && !TRIM_HW_CHANS.has(ch);
    const strip = document.createElement('div');
    strip.className = 'mx-strip' + (muted?' muted':'') + (disabled?' disabled':'');
    strip.title = disabled ? 'Channel has no physical trim pot' : '';
    const label = (kind==='trim' ? names.chan[i] : names.out[i]) || `Ch ${ch}`;
    strip.innerHTML = `
      <div class="mx-lbl">${escHtml(label)}</div>
      <div class="mx-ch">${ch.toString().padStart(2,'0')}</div>
      <div class="mx-rail">
        <input type="range" class="mx-fader" min="0" max="${max}" value="${cur}"
          ${disabled?'disabled':''}
          oninput="onFader('${kind}', ${i}, this.value)">
      </div>
      <div class="mx-val" id="${kind}-v${i}">${muted?'MUTE':cur}</div>`;
    container.appendChild(strip);
  });
}

function onFader(kind, i, val){
  val = parseInt(val, 10);
  const arr = kind==='trim' ? pstate.trim : pstate.gains;
  arr[i] = val;
  const disp = document.getElementById(`${kind}-v${i}`);
  if(disp) disp.textContent = (kind==='trim' && val===33) ? 'MUTE' : val;
  // Also toggle muted class on the containing strip
  const strip = disp && disp.closest('.mx-strip');
  if(strip){
    strip.classList.toggle('muted', kind==='trim' && val===33);
  }
  markDirty();
}

function markDirty(){
  // Capture any text input changes back into pstate
  pstate.name_full = document.getElementById('pp-name').value;
  pstate.name_nick = document.getElementById('pp-nick').value;
  pstate.mode      = document.getElementById('pp-mode').value;
  // Update the tabs if name changed
  names.preset[preset] = pstate.name_full || ('Preset '+(preset+1));
  // Stash a snapshot so edits survive preset switching — but if the edit brings
  // the preset back to its pristine baseline, it's no longer dirty.
  const snap = snapshotCurrent();
  const clean = pristineCache[preset] && snapEqual(snap, pristineCache[preset]);
  if(clean){ delete dirtyCache[preset]; } else { dirtyCache[preset] = snap; }
  msg(clean ? '↩ Matches device' : '⚠ Unsaved', clean ? '#888' : '#ffcc00');
  const activeTab = document.querySelector('.ptab.act');
  if(activeTab){
    activeTab.classList.toggle('dirty', !clean);
    activeTab.textContent = (clean ? '' : '● ') +
      (preset+1).toString().padStart(3,'0') + ' ' + names.preset[preset];
  }
  updateDisp();
  renderDevice();
}

// ── Jack columns ──────────────────────────────────────────────────────────────
function buildJacks(){
  const jl=document.getElementById('jleft'), jr=document.getElementById('jright');
  const lh=jl.firstElementChild, rh=jr.firstElementChild;
  jl.innerHTML=''; jl.appendChild(lh);
  jr.innerHTML=''; jr.appendChild(rh);

  for(let ch=1;ch<=16;ch++){
    const ic=conns.filter(c=>c.in_ch===ch).length;
    const oc=conns.filter(c=>c.out_ch===ch).length;
    const inn=names.chan[ch-1]||'Return '+ch;
    const outn=names.out[ch-1]||'Send '+ch;

    const lr=document.createElement('div');
    lr.className='jr'+(ic?' conn':'');
    lr.innerHTML=`<div class="jsk${ic?' lit':''}" id="lsk${ch}"></div>
      <div class="jinfo"><div class="jn">${escHtml(inn)}</div>
      <div class="jid${ic?' lit':''}">IN ${String(ch).padStart(2,'0')}${ic?' ×'+ic:''}</div></div>`;
    lr.querySelector('.jsk').addEventListener('mousedown',e=>startDrag(e,'in',ch));
    jl.appendChild(lr);

    const rr=document.createElement('div');
    rr.className='jr'+(oc?' conn':'');
    rr.innerHTML=`<div class="jinfo" style="text-align:right">
      <div class="jn">${escHtml(outn)}</div>
      <div class="jid${oc?' lit':''}" style="text-align:right">${oc?'×'+oc+' ':''}OUT ${String(ch).padStart(2,'0')}</div></div>
      <div class="jsk${oc?' lit':''}" id="rsk${ch}"></div>`;
    rr.querySelector('.jsk').addEventListener('mousedown',e=>startDrag(e,'out',ch));
    jr.appendChild(rr);
  }
  setTimeout(drawCables,25);
}

// ── Cables ────────────────────────────────────────────────────────────────────
function jackXY(side,ch){
  const area=document.getElementById('rarea');
  const el=document.getElementById((side==='in'?'lsk':'rsk')+ch);
  if(!el||!area) return {x:0,y:0};
  const er=el.getBoundingClientRect(), ar=area.getBoundingClientRect();
  return {x:side==='in'?145:area.clientWidth-145, y:er.top-ar.top+er.height/2};
}

function drawCables(mx,my){
  const svg=document.getElementById('rsvg');
  const area=document.getElementById('rarea');
  if(!svg||!area) return;
  const w=area.clientWidth-290, h=area.clientHeight;
  svg.style.left='145px'; svg.style.width=w+'px'; svg.style.height=h+'px';
  svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
  svg.innerHTML='';

  conns.forEach((c,i)=>{
    const p1=jackXY('in',c.in_ch), p2=jackXY('out',c.out_ch);
    cable(svg,0,p1.y,w,p2.y,c.color,2.5,false,i);
  });
  if(drag&&mx!==undefined){
    const a=jackXY(drag.side,drag.ch);
    cable(svg,drag.side==='in'?0:w,a.y,mx-145,my,COLORS[(drag.ch-1)%COLORS.length],2,true);
  }
}

function cable(svg,x1,y1,x2,y2,col,w,dash,idx){
  const dx=Math.abs(x2-x1)*0.45+25;
  const d=`M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}`;
  const p=document.createElementNS('http://www.w3.org/2000/svg','path');
  p.setAttribute('d',d); p.setAttribute('stroke',col); p.setAttribute('stroke-width',w);
  p.setAttribute('fill','none'); p.setAttribute('stroke-linecap','round');
  p.setAttribute('opacity',dash?'0.4':'0.85');
  if(dash) p.setAttribute('stroke-dasharray','7,4');
  svg.appendChild(p);
  if(idx!==undefined){
    const hit=p.cloneNode();
    hit.setAttribute('stroke','transparent'); hit.setAttribute('stroke-width','12');
    hit.style.cursor='pointer'; hit.style.pointerEvents='stroke';
    hit.addEventListener('click',()=>removeConn(idx));
    svg.appendChild(hit);
    [[x1,y1],[x2,y2]].forEach(([cx,cy])=>{
      const c2=document.createElementNS('http://www.w3.org/2000/svg','circle');
      c2.setAttribute('cx',cx);c2.setAttribute('cy',cy);
      c2.setAttribute('r',4);c2.setAttribute('fill',col);
      svg.appendChild(c2);
    });
  }
}

// ── Drag ──────────────────────────────────────────────────────────────────────
function startDrag(e,side,ch){
  e.preventDefault();
  drag={side,ch};
  document.getElementById((side==='in'?'lsk':'rsk')+ch)?.classList.add('drag');
  const ar=document.getElementById('rarea').getBoundingClientRect();
  const mv=ev=>drawCables(ev.clientX-ar.left+145,ev.clientY-ar.top);
  const up=ev=>{
    document.getElementById((side==='in'?'lsk':'rsk')+ch)?.classList.remove('drag');
    const el=document.elementFromPoint(ev.clientX,ev.clientY);
    const id=el?.id||el?.closest?.('[id]')?.id||'';
    const m=id.match(/^(l|r)sk(\d+)$/);
    if(m){
      const tside=m[1]==='l'?'in':'out', tch=parseInt(m[2]);
      if(drag.side==='in'&&tside==='out') addConn(drag.ch,tch);
      else if(drag.side==='out'&&tside==='in') addConn(tch,drag.ch);
    }
    drag=null; document.removeEventListener('mousemove',mv); document.removeEventListener('mouseup',up);
    drawCables();
  };
  document.addEventListener('mousemove',mv); document.addEventListener('mouseup',up);
}

function addConn(in_ch,out_ch){
  if(conns.some(c=>c.in_ch===in_ch&&c.out_ch===out_ch)) return;
  conns.push({in_ch,out_ch,color:COLORS[(in_ch-1)%COLORS.length]});
  buildJacks(); statsUpdate(); markDirty();
}
function removeConn(i){
  conns.splice(i,1); buildJacks(); statsUpdate(); markDirty();
}
function statsUpdate(){
  document.getElementById('sb-c').textContent=conns.length;
  document.getElementById('sb-a').textContent=new Set(conns.map(c=>c.out_ch)).size;
}

// ── Toolbar actions ───────────────────────────────────────────────────────────
async function clearAll(){if(!(await uiConfirm('Clear all connections for this preset?',{okText:'Clear',danger:true})))return;conns=[];buildJacks();drawCables();markDirty();msg('Cleared','#ffcc00');}
function make1to1(){conns=Array.from({length:16},(_,i)=>({in_ch:i+1,out_ch:i+1,color:COLORS[i%16]}));buildJacks();markDirty();msg('⚠ 1:1 set','#ffcc00');}
function clearPreset(){clearAll();}

// Reset the CURRENT preset's every field to factory defaults (the decoded
// factory pattern). Staged only — user reviews then clicks Send to LR.
async function resetPresetDefaults(){
  const num = (preset+1).toString().padStart(3,'0');
  if(!(await uiConfirm('Reset preset #'+num+' to factory defaults?\n\n'
    +'Name "Preset #'+num+'", Loop mode, no routes, trims 0, gains 127, '
    +'no amp overrides, empty loop groups.\n\nStaged only — review, then Send to LR.',
    {title:'Reset preset', okText:'Reset', danger:true})))return;
  conns = [];
  pstate = {
    name_full: 'Preset #'+num,
    name_nick: 'Pre -'+num,
    mode: 'loop',
    trim: Array(16).fill(0),
    gains: Array(16).fill(127),
    amps: Array(4).fill(0),
    loop_g1: Array.from({length:16},()=>({loop:0,init:'on'})),
    loop_g2: Array.from({length:16},()=>({loop:0,init:'on'})),
    loaded: true
  };
  renderProps(); buildJacks(); renderDevice(); markDirty();
  document.getElementById('sb-c').textContent=conns.length;
  document.getElementById('sb-a').textContent=0;
  msg('⚠ Reset to defaults — review, then Send','#ffcc00',3000);
}

// Loop-def / tie source toggle (Live device ⇄ Capture-time reference).
async function setAuxSource(src){
  const r = await fetch('/api/aux_source',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({source:src})}).then(r=>r.json()).catch(()=>null);
  if(!r||!r.ok){msg('Source switch failed','#cc4444',2500);return;}
  if(r.loopdefs) loopdefs = r.loopdefs;
  syncAuxSourceUI(r.source, r.live_available);
  renderLoopDefsPanel();
  await loadTies();
  await loadGlobalCfg();
  msg(r.source==='live'?'Showing LIVE device values':'Showing capture-time reference','#44cc44',2500);
}

// Pull current source + live availability from the server and reflect it.
async function refreshAuxSourceUI(){
  try{
    const s=await fetch('/api/aux_source').then(r=>r.json());
    syncAuxSourceUI(s.source, s.live_available);
  }catch(e){}
}

// Reflect the active source + availability in the toggle buttons.
function syncAuxSourceUI(source, liveAvailable){
  const live=document.getElementById('srcb-live'), ref=document.getElementById('srcb-ref');
  if(!live||!ref) return;
  live.classList.toggle('act', source==='live');
  ref.classList.toggle('act', source==='reference');
  live.textContent=(source==='live'?'● ':'○ ')+'Live device';
  ref.textContent =(source==='reference'?'● ':'○ ')+'Capture-time';
  live.disabled = (liveAvailable===false);
  live.title = (liveAvailable===false) ? 'Connect to the Router to read live values' : '';
}

function copyConns(){copied=JSON.parse(JSON.stringify(conns));msg('Copied','#44cc44',2000);}
function pasteConns(){if(!copied){uiToast('Nothing copied','err');return;}conns=JSON.parse(JSON.stringify(copied));buildJacks();markDirty();msg('⚠ Pasted','#ffcc00');}

async function discardEdits(){
  if(!dirtyCache[preset]){msg('Nothing to revert','#888',2000);return;}
  if(!(await uiConfirm(`Discard unsaved edits to preset ${preset+1}?`,{okText:'Discard',danger:true}))) return;
  delete dirtyCache[preset];
  loadPreset();
  buildTabs();
}

// Warn on close if there are unsaved edits
window.addEventListener('beforeunload', (e)=>{
  if(Object.keys(dirtyCache).length > 0){
    e.preventDefault();
    e.returnValue = '';
  }
});

async function sendPreset(){
  if(!midiOK){uiToast('Connect to the Router first — click Connect.','err');return;}
  // Capture latest inputs
  pstate.name_full = document.getElementById('pp-name').value;
  pstate.name_nick = document.getElementById('pp-nick').value;
  pstate.mode      = document.getElementById('pp-mode').value;
  const body = {
    preset_idx: preset,
    connections: conns.map(c=>[c.in_ch,c.out_ch]),
    name_full:  pstate.name_full,
    name_nick:  pstate.name_nick,
    mode:       pstate.mode,
    trim:       pstate.trim,
    gains:      pstate.gains,
    amps:       pstate.amps,
    loop_g1:    pstate.loop_g1,
    loop_g2:    pstate.loop_g2
  };
  const r=await fetch('/api/write_preset',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)
  }).then(r=>r.json());
  if(r.ok){
    msg(`✓ Written (${r.bytes}B)`,'#44cc44',3000);
    showBanner(`✓ Preset ${preset+1} sent (${r.bytes} bytes)`, '#44cc44', 3000);
    // The device now matches the staged state — make THIS the pristine baseline
    // and clear dirty, so the ● reflects reality (no longer different from device).
    pristineCache[preset] = snapshotCurrent();
    delete dirtyCache[preset];
    buildTabs();
  } else {
    const err = r.error || 'unknown error — check the Log tab';
    uiToast('Send failed: '+err,'err');
    showBanner('✗ Send failed: '+err, '#cc4444', 6000);
  }
  refreshLog();
}

// Write every staged (dirty) preset to the device. Unlike Restore .syx — which writes a
// whole loaded backup over everything — this pushes the EDITOR's staged state, so it's
// the "edit offline, then push" path. Each preset goes through the same
// surgical /api/write_preset as Send to LR, so only changed fields are transmitted and
// presets that already match are skipped server-side (noop).
async function pushConfig(){
  if(!midiOK){uiToast('Connect to the Router first — click Connect.','err');return;}
  // Fold the on-screen preset in, so a just-made edit isn't left behind.
  const cur = snapshotCurrent();
  if(!(pristineCache[preset] && snapEqual(cur, pristineCache[preset]))) dirtyCache[preset]=cur;

  const idxs = Object.keys(dirtyCache).map(Number).sort((a,b)=>a-b);
  if(!idxs.length){uiToast('No staged edits to push — open a config or make an edit first.','err');return;}
  if(!(await uiConfirm(`Push ${idxs.length} staged preset(s) to the Router? `
      +`Only fields that differ from the device are written — but this does overwrite `
      +`those presets on the hardware.`,
      {title:'Push Config to LR', okText:`Push ${idxs.length}`, danger:true}))) return;

  let written=0, noop=0, failed=0; const errs=[];
  for(const i of idxs){
    const s=dirtyCache[i], ps=s.pstate;
    const body={preset_idx:i, connections:s.conns.map(c=>[c.in_ch,c.out_ch]),
      name_full:ps.name_full, name_nick:ps.name_nick, mode:ps.mode, trim:ps.trim,
      gains:ps.gains, amps:ps.amps, loop_g1:ps.loop_g1, loop_g2:ps.loop_g2};
    let r;
    try{
      r=await fetch('/api/write_preset',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(x=>x.json());
    }catch(e){ r={ok:false,error:e.message}; }
    if(r && r.ok){
      if(r.noop) noop++; else written++;
      pristineCache[i]=JSON.parse(JSON.stringify(s));
      delete dirtyCache[i];
    } else {
      failed++;
      if(errs.length<3) errs.push(`#${i+1}: ${(r&&r.error)||'unknown'}`);
    }
    const done=written+noop+failed;
    showBanner(`⏳ Pushing config — ${done} / ${idxs.length} (${written} written, `
               +`${noop} unchanged${failed?`, ${failed} failed`:''})…`, '#ffcc00');
  }
  buildTabs(); await loadPreset();
  if(failed){
    showBanner(`✗ Push finished with errors — ${written} written, ${noop} unchanged, `
               +`${failed} failed. ${errs.join('; ')}`, '#cc4444', 12000);
    uiToast(`${failed} preset(s) failed to write — check the Log tab`,'err');
  } else {
    showBanner(`✓ Push complete — ${written} preset(s) written to the device`
               +`${noop?`, ${noop} already matched`:''}.`, '#44cc44', 8000);
    msg(`✓ Pushed ${written} preset(s)`,'#44cc44',4000);
  }
  refreshLog();
}

// ── JSON save/load ────────────────────────────────────────────────────────────
function openJSON(){document.getElementById('fi-json').click();}

// Build an editor snapshot ({conns,pstate}) from an /api/preset payload.
function snapFromServer(d){
  return {
    conns:(d.connections||[]).map(c=>({in_ch:c[0],out_ch:c[1],
                                       color:COLORS[(c[0]-1)%COLORS.length]})),
    pstate:{
      name_full:d.name_full||'', name_nick:d.name_nick||'', mode:d.mode||'loop',
      trim: (d.trim  && d.trim.length===16)  ? d.trim.slice()  : Array(16).fill(0),
      gains:(d.gains && d.gains.length===16) ? d.gains.slice() : Array(16).fill(127),
      amps: (d.amps  && d.amps.length===4)   ? d.amps.slice()  : Array(4).fill(0),
      loop_g1:(d.loop_g1 && d.loop_g1.length===16) ? d.loop_g1.map(s=>({...s})) : emptyLoopGroup(),
      loop_g2:(d.loop_g2 && d.loop_g2.length===16) ? d.loop_g2.map(s=>({...s})) : emptyLoopGroup(),
      loaded:!!d.loaded
    }
  };
}

// Stage a parsed config over the device: every preset whose contents differ becomes a
// pending edit (yellow ●), ready for "Push Config". Fields absent from a file fall back
// to the device's current values, so a partial file only stages what it carries.
// Returns {staged, legacy}.
//
// LEGACY (pre-v11) FILES ARE NAME-ONLY. Older builds' Save read the *server's* copy of
// the device instead of the editor's staged edits, so an offline save wrote 256 presets
// of `connections: []` and a hardcoded `gains: 112` — placeholders, not real data, and
// indistinguishable from a deliberate "no routing / these gains". Honouring them would
// silently wipe the device's routing and rewrite every gain. Names are the one field
// those files captured truthfully (they come from the editor's own name store), so for
// v10 that's all we stage.
async function applyConfigSnapshot(snap){
    const legacy = (snap.version !== 'v11');
    if(snap.names){
      names=snap.names;
      await fetch('/api/names',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(names)});
    }
    let staged=0;
    for(const p of snap.presets){
      const i=p.index;
      if(typeof i!=='number' || i<0 || i>255) continue;
      const d=await fetch('/api/preset/'+i).then(r=>r.json());
      const base=snapFromServer(d);
      const want=JSON.parse(JSON.stringify(base));
      if(typeof p.name==='string')       want.pstate.name_full=p.name;
      if(!legacy){
        if(Array.isArray(p.connections))
          want.conns=p.connections.map(c=>({in_ch:c[0],out_ch:c[1],
                                            color:COLORS[(c[0]-1)%COLORS.length]}));
        if(typeof p.name_nick==='string')  want.pstate.name_nick=p.name_nick;
        if(typeof p.mode==='string')       want.pstate.mode=p.mode;
        if(Array.isArray(p.gains) && p.gains.length===16) want.pstate.gains=p.gains.slice();
        if(Array.isArray(p.trim)  && p.trim.length===16)  want.pstate.trim=p.trim.slice();
        if(Array.isArray(p.amps)  && p.amps.length===4)   want.pstate.amps=p.amps.slice();
        if(Array.isArray(p.loop_g1) && p.loop_g1.length===16) want.pstate.loop_g1=p.loop_g1.map(s=>({...s}));
        if(Array.isArray(p.loop_g2) && p.loop_g2.length===16) want.pstate.loop_g2=p.loop_g2.map(s=>({...s}));
      }
      pristineCache[i]=base;
      if(snapEqual(want,base)){ delete dirtyCache[i]; }
      else { dirtyCache[i]=want; staged++; }
      if(i % 32 === 0) showBanner(`⏳ Loading config — ${i} / 256…`, '#ffcc00');
    }
    buildTabs(); buildNameInputs();
    await loadPreset();
    showPanel('routes');
    return {staged, legacy};
}

async function onJSONFile(input){
  const file=input.files[0]; if(!file) return;
  try{
    const snap=JSON.parse(await file.text());
    if(!snap.presets){uiToast('Invalid config file','err');return;}
    const {staged, legacy}=await applyConfigSnapshot(snap);
    const note = legacy ? ' (older format — preset NAMES only; its routing/gains are '
                        + 'placeholders and were ignored)' : '';
    if(staged) showBanner(`✓ Loaded ${file.name} — ${staged} preset(s) staged${note}. `
                          +`Review, then ⇈ Push Config to write them to the device.`, '#ffcc00', 12000);
    else       showBanner(`✓ Loaded ${file.name} — already matches the device, nothing staged${note}.`,
                          '#44cc44', 6000);
    msg('✓ Loaded '+file.name,'#44cc44',3000);
  }catch(e){uiToast('Failed: '+e.message,'err');}
  input.value='';
}

async function saveJSON(){
  // Export the EDITOR's state, not the device's: staged (unsent) edits win over the
  // server's copy for every preset. Offline — where Send can't reach a router — the
  // server holds nothing, so reading it alone would silently save an empty config.
  const staged = Object.assign({}, dirtyCache);
  const cur = snapshotCurrent();          // the preset on screen may not be in dirtyCache yet
  if(!(pristineCache[preset] && snapEqual(cur, pristineCache[preset]))) staged[preset] = cur;

  const snap={version:'v11',saved:new Date().toISOString(),names,presets:[]};
  for(let i=0;i<256;i++){
    const d=await fetch('/api/preset/'+i).then(r=>r.json());
    const s  = staged[i];
    const ps = s ? s.pstate : null;
    snap.presets.push({
      index:i,
      name:        ps ? ps.name_full : (names.preset[i] || d.name_full || 'P'+(i+1)),
      name_nick:   ps ? ps.name_nick : (d.name_nick || ''),
      mode:        ps ? ps.mode      : (d.mode || 'loop'),
      connections: s  ? s.conns.map(c=>[c.in_ch,c.out_ch]) : (d.connections || []),
      gains:       ps ? ps.gains : (d.gains || Array(16).fill(127)),
      trim:        ps ? ps.trim  : (d.trim  || Array(16).fill(0)),
      amps:        ps ? ps.amps  : (d.amps  || Array(4).fill(0)),
      loop_g1:     ps ? ps.loop_g1 : (d.loop_g1 || emptyLoopGroup()),
      loop_g2:     ps ? ps.loop_g2 : (d.loop_g2 || emptyLoopGroup()),
      staged:      !!s
    });
    if(i % 32 === 0) showBanner(`⏳ Saving config — ${i} / 256…`, '#ffcc00');
  }
  const blob=new Blob([JSON.stringify(snap,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');a.href=url;a.download='lr_a16_config.json';a.click();
  URL.revokeObjectURL(url);
  const n = Object.keys(staged).length;
  showBanner(`✓ Saved lr_a16_config.json — ${n} preset(s) with staged edits`, '#44cc44', 5000);
  msg('✓ Saved lr_a16_config.json','#44cc44',3000);
}

// ── SysEx file ────────────────────────────────────────────────────────────────
function showBanner(text, color='#ffcc00', autoHideMs=0){
  const b=document.getElementById('banner');
  b.textContent=text; b.style.color=color; b.style.display='block';
  if(autoHideMs) setTimeout(()=>{if(b.textContent===text) b.style.display='none';}, autoHideMs);
}

async function onSYXFile(input){
  const file=input.files[0]; if(!file) return;
  const st=document.getElementById('syx-status');
  const kb = Math.round(file.size/1024);
  st.textContent=`Reading ${file.name} (${kb} KB)…`; st.style.color='#ffcc00';
  showBanner(`⏳ Loading ${file.name} (${kb} KB)…`, '#ffcc00');
  const ab=await file.arrayBuffer();
  st.textContent=`Uploading ${kb} KB to parser…`; st.style.color='#ffcc00';
  const r=await fetch('/api/load_bytes',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({bytes:Array.from(new Uint8Array(ab)),filename:file.name})
  }).then(r=>r.json());
  if(r.ok){
    const summary=`✓ ${file.name} — ${r.count} messages, ${r.presets} presets loaded`;
    st.textContent=summary; st.style.color='#44cc44';
    showBanner(summary, '#44cc44', 4000);
    // Refresh preset-name cache + loop defs from server
    try{
      const n=await fetch('/api/names').then(r=>r.json());
      if(n.preset && n.preset.length) names.preset=n.preset;
      if(n.chan   && n.chan.length)   names.chan  =n.chan;
      if(n.out    && n.out.length)    names.out   =n.out;
      buildTabs(); buildNameInputs();
    }catch(e){}
    try{
      const l=await fetch('/api/loopdefs').then(r=>r.json());
      if(l.loopdefs && l.loopdefs.length) loopdefs = l.loopdefs;
      renderLoopDefsPanel();
    }catch(e){}
    await loadTies();
    await loadGlobalCfg();
    await loadPreset();
  }else{
    const err='✗ Failed: '+(r.error||'unknown');
    st.textContent=err; st.style.color='#cc4444';
    showBanner(err, '#cc4444', 6000);
  }
  input.value=''; refreshLog();
}

// Write a user-loaded .syx backup over every record on the device. Deliberately NOT
// available straight after Connect: at that point the server's packet set is the bundled
// write-base reference, not a read of the attached device, so restoring it would revert
// the device to that snapshot. The server enforces the same rule (see api_restore_all).
async function restoreAll(){
  const s=await fetch('/api/summary').then(r=>r.json());
  const st=await fetch('/api/state').then(r=>r.json());
  if(!st.restore_src){
    uiToast('Load a .syx backup first — Restore writes that backup to the device. '
            +'(Connect alone loads the bundled write-base, not your device\'s state.)','err');
    return;
  }
  if(!s.total){uiToast('Load a .syx file first','err');return;}
  if(!midiOK){uiToast('Connect to the Router first — click Connect.','err');return;}
  // ~150ms/message × 440 messages ≈ 66 seconds. Warn the user.
  const seconds = Math.ceil(s.total * 0.15);
  if(!(await uiConfirm(`Write EVERY record from "${st.restore_src}" (all ${s.total} messages) `
    +`to the device? This overwrites all 256 presets, the loop definitions and the wiring `
    +`ties — anything currently on the Router that isn't in that backup is lost. `
    +`Takes ~${seconds}s; progress shows in the header.`,
    {title:'Destructive — restore backup to device', okText:'Restore backup', danger:true}))) return;
  const r=await fetch('/api/restore_all',{method:'POST'}).then(r=>r.json());
  // The banner is updated via socketio events, but also show a summary alert.
  if(!r.ok) uiToast('Restore failed: '+(r.error||'unknown'),'err');
  refreshLog();
}

async function clearDump(){
  if(!(await uiConfirm('Clear loaded SysEx data?',{okText:'Clear',danger:true})))return;
  await fetch('/api/clear',{method:'POST'});
  document.getElementById('syx-status').textContent='';
  conns=[]; buildJacks(); drawCables();
}

// ── Names ─────────────────────────────────────────────────────────────────────
function buildNameInputs(){
  // Preset names — 256
  const pg=document.getElementById('ng-preset'); pg.innerHTML='';
  for(let i=0;i<256;i++){
    const inp=document.createElement('input'); inp.type='text'; inp.id='pn'+i;
    inp.value=names.preset[i]||''; inp.placeholder='P'+(i+1); inp.style.fontSize='10px';
    pg.appendChild(inp);
  }
  // Channel names — 16 each
  ['ng-chan','ng-out'].forEach((gid,side)=>{
    const g=document.getElementById(gid); g.innerHTML='';
    for(let i=0;i<16;i++){
      const inp=document.createElement('input'); inp.type='text';
      inp.id=(side?'on':'cn')+i;
      inp.value=(side?names.out:names.chan)[i]||''; inp.placeholder=(side?'Out':'In')+(i+1);
      inp.style.fontSize='10px'; g.appendChild(inp);
    }
  });
}

async function saveNames(){
  names.preset=Array.from({length:256},(_,i)=>document.getElementById('pn'+i)?.value||(names.preset[i]||'P'+(i+1)));
  names.chan=Array.from({length:16},(_,i)=>document.getElementById('cn'+i)?.value||(names.chan[i]||'In'+(i+1)));
  names.out=Array.from({length:16},(_,i)=>document.getElementById('on'+i)?.value||(names.out[i]||'Out'+(i+1)));
  await fetch('/api/names',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(names)});
  buildTabs(); buildJacks();
  uiToast('Names saved','ok');
}

// ── Misc ──────────────────────────────────────────────────────────────────────
let _msgTimer;
function msg(text,color='#666',timeout=0){
  const e=document.getElementById('unsaved');
  e.textContent=text; e.style.color=color;
  if(timeout){clearTimeout(_msgTimer);_msgTimer=setTimeout(()=>{if(e.textContent===text)e.textContent='';},timeout);}
}

function clearLog(){document.getElementById('logw').innerHTML='';}

async function refreshLog(){
  const d=await fetch('/api/log?since=0').then(r=>r.json());
  const el=document.getElementById('logw');
  el.innerHTML=d.entries.slice(-100).map(e=>
    `<div class="le ${escHtml(e.level)}"><span class="ts">[${escHtml(e.ts)}]</span><span class="m"> ${escHtml(e.msg)}</span></div>`
  ).join('')||'<div style="color:#444">No activity yet.</div>';
  el.scrollTop=el.scrollHeight;
}

window.addEventListener('resize',()=>drawCables());
init();
</script>
</body>
</html>'''

def _existing_instance(port):
    """True if the port is already serving THIS editor (its /api/state answers).
    Lets a second launch of the packaged app just front the running one instead
    of dying silently on 'Address already in use' (console=False builds)."""
    try:
        from urllib.request import urlopen
        import json as _json
        with urlopen(f'http://127.0.0.1:{port}/api/state', timeout=2) as r:
            return 'version' in _json.loads(r.read().decode())
    except Exception:
        return False

if __name__=='__main__':
    # --debug enables /api/send_raw (arbitrary bytes to the device); off by default.
    DEBUG_ENDPOINTS = '--debug' in sys.argv
    # Localhost-only by default — this is an unauthenticated tool that writes to
    # your hardware. Override with FAMC_HOST=0.0.0.0 ONLY if you understand the risk.
    host = os.environ.get('FAMC_HOST', '127.0.0.1')
    log('info',f"FAMC Liquid Router A-16 — USB Direct Editor v{APP_VERSION} "
               f"(read/write) — {platform.system()}")
    log('info',f'Open http://localhost:{PORT}  (bound to {host}'
               f'{"; send_raw debug ON" if DEBUG_ENDPOINTS else ""})')
    want_browser = os.environ.get('FAMC_NO_BROWSER') != '1' and '--debug' not in sys.argv
    # Single-instance: if an editor is already serving this port, front it and exit.
    if _existing_instance(PORT):
        log('info', f'Editor already running on port {PORT} — opening it instead.')
        if want_browser:
            try:
                import webbrowser
                webbrowser.open(f'http://localhost:{PORT}/')
            except Exception:
                pass
        sys.exit(0)
    try:
        load_offline_reference()
    except Exception as e:
        log('error', f'Could not load bundled reference dump: {e}')
    # Auto-open the browser unless headless/debug or explicitly disabled.
    if want_browser:
        try:
            import webbrowser, threading as _th
            _th.Timer(1.0, lambda: webbrowser.open(f'http://localhost:{PORT}/')).start()
        except Exception:
            pass
    try:
        socketio.run(app,host=host,port=PORT,debug=False,allow_unsafe_werkzeug=True)
    except OSError as e:
        # Port taken by something that isn't us — say so instead of dying silently.
        log('error', f'Cannot bind {host}:{PORT} ({e}). Another app owns the port — '
                     f'free it or set FAMC_PORT to a different port.')
        sys.exit(1)
