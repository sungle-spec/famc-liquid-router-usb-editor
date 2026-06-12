"""Protocol round-trip tests for the FAMC Liquid Router USB editor.

These cover the pure byte-level encoders/decoders — the part that, if it
regresses, silently corrupts a user's presets. They run against the committed
real-device fixtures in scripts/ARTIFACTS/ (no hardware needed):

    pytest tests/
"""
import os, sys
import pytest

# Import app.py from the repo root (it doesn't start the server on import).
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('FAMC_NO_BROWSER', '1')
import app  # noqa: E402

ART = os.path.join(ROOT, 'scripts', 'ARTIFACTS')
V6_PHASE1 = os.path.join(ART, 'lr_v6_phase1.bin')
DIN_PHASE1 = os.path.join(ART, 'lr_din_phase1.syx')


# ── nibble pack/unpack ─────────────────────────────────────────────────────────
def test_nibble_roundtrip():
    # nibble_dec caps at 498 nibbles (= 249 bytes), the real decoded-payload bound.
    for data in (b'', b'\x00\x7f\x40', bytes(range(249)), bytes([(i * 7) % 256 for i in range(200)])):
        assert app.nibble_dec(app.nibble_enc(data)) == data

def test_nibble_enc_is_7bit_safe():
    # Encoded stream must never exceed 0x7F (it shares a sysex frame).
    enc = app.nibble_enc(bytes(range(256)))
    assert all(b <= 0x7F for b in enc)


# ── (hi,lo) byte pairs (gains/trims/loop-def channels) ─────────────────────────
@pytest.mark.parametrize('v', [0, 1, 15, 16, 100, 112, 127])
def test_hilo_byte_roundtrip(v):
    enc = app.encode_hilo_byte(v)
    assert app.decode_hilo_byte(enc, 0) == v


# ── loop groups: byte = (init<<7) | loop_ref, odd byte ignored ─────────────────
def test_loop_group_roundtrip():
    slots = [{'loop': 0, 'init': 'on'} for _ in range(16)]
    slots[0] = {'loop': 5, 'init': 'on'}
    slots[1] = {'loop': 30, 'init': 'off'}
    slots[7] = {'loop': 1, 'init': 'off'}
    raw = app.encode_loop_group(slots)
    out = app.decode_loop_group(raw, 0)
    for a, b in zip(slots, out):
        assert a['loop'] == b['loop']
        if a['loop']:                      # init only meaningful on filled slots
            assert a['init'] == b['init']

def test_loop_group_empty_is_zero():
    raw = app.encode_loop_group([{'loop': 0, 'init': 'on'}] * 16)
    assert raw == bytes(32)


# ── routing matrix decode/encode over a real template ──────────────────────────
def test_routing_roundtrip_on_real_packet():
    msgs = _din_preset_packets()
    tpl = app.nibble_dec(msgs[0][12:-1])
    conns = [(1, 5), (3, 3), (16, 16), (7, 1)]
    enc = app.encode_routing(conns, bytearray(tpl))
    assert sorted(app.decode_routing(enc)) == sorted(conns)


# ── splice_preset: no-op identity must not corrupt unrelated bytes ─────────────
def test_splice_preset_noop_identity():
    pkt = _din_preset_packets()[100]          # a default preset record
    out = app.splice_preset(pkt, {})
    # Only the trailer is normalised; everything else is byte-identical.
    assert bytes(out[:-2]) == bytes(pkt[:-2])
    assert out[-1] == 0xF7

def test_splice_preset_name_only_changes_name_region():
    pkt = _din_preset_packets()[100]
    out = app.splice_preset(pkt, {'name_full': 'UNIT TEST'})
    diff = [i for i in range(min(len(pkt), len(out))) if pkt[i] != out[i]]
    lo, hi = app.NAME_FULL_OFF, app.NAME_FULL_OFF + app.NAME_FULL_LEN * 2
    assert diff, 'name change should alter bytes'
    assert all(lo <= i < hi for i in diff), f'changes leaked outside name region: {diff}'


# ── live v6 decode of the real dump matches the factory-default pattern ─────────
def test_v6_default_presets_decode():
    raw = open(V6_PHASE1, 'rb').read()
    recs = app._v6_records(raw)
    for idx in (99, 150, 200, 249):           # known default presets
        p = app._v6_decode(recs[idx])
        assert p['name'] == f'Preset #{idx+1}'
        assert p['mode'] == 'loop'
        assert p['connections'] == []
        assert p['gains'] == [127] * 16
        assert p['trims'] == [0] * 16
        assert p['amps'] == [0, 0, 0, 0]


# ── global device settings (MIDI channel) in the cmd=0x0E global record ─────────
def test_global_config_decodes_reference():
    raw = open(DIN_PHASE1, 'rb').read()
    cfg = app.decode_global_config(raw)
    assert cfg == {'midi_channel': 15, 'sysex_id': 122}   # this device, factory ID

def test_global_config_matches_live_block():
    # The live cmd-0x0B block must agree with the nibble-decoded DIN record.
    din = app.decode_global_config(open(DIN_PHASE1, 'rb').read())
    gb = open(os.path.join(ART, 'usb_cmd_0b.bin'), 'rb').read()
    assert app.decode_usb_global_config(gb) == din

@pytest.mark.parametrize('ch', [1, 8, 16])
def test_global_config_apply_is_surgical(ch):
    raw = open(DIN_PHASE1, 'rb').read()
    nr = bytearray(raw)
    app.apply_global_config(nr, {'midi_channel': ch})
    assert app.decode_global_config(bytes(nr))['midi_channel'] == ch
    pair = app._global_din_off(app.GLOBAL_MIDI_CHANNEL_OFF)
    diff = [i for i in range(len(raw)) if raw[i] != nr[i]]
    assert all(i in (pair, pair + 1) for i in diff), f'changes leaked: {diff}'

@pytest.mark.parametrize('ch', [0, 17, -1])
def test_global_config_rejects_bad_channel(ch):
    with pytest.raises(ValueError):
        app.apply_global_config(bytearray(open(DIN_PHASE1, 'rb').read()),
                                {'midi_channel': ch})


# ── helpers ────────────────────────────────────────────────────────────────────
def _din_preset_packets():
    """Parse the DIN reference into the per-preset 0x0A packets via load_bytes."""
    app.load_bytes(open(DIN_PHASE1, 'rb').read())
    return [app.dump_map[i]['raw'] for i in range(256)]
