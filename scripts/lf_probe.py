#!/usr/bin/env python3
"""
Probe the Liquid Foot+ (custom PID 0x87C0) directly via pyftdi/D2XX.

The LF+ Editor uses javax.sound.midi (raw MIDI at 31250 baud over FTDI). The
device 'does nothing unless the editor opens' -> likely a connect handshake.
This tries the documented LF command set (from the decompiled JAR: CMD_*),
in a few plausible sysex framings, listening for any reply.

Read-style/handshake opcodes only (GET 0x04-0x09 + CONNECTION_TEST 0x0A).
"""
import sys, time
from pyftdi.ftdi import Ftdi

LF_VID, LF_PID = 0x0403, 0x87C0
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])

for pid in range(0x87C0, 0x87D0):
    try: Ftdi.add_custom_product(LF_VID, pid)
    except ValueError: pass


def listen(ft, seconds):
    buf = bytearray(); t0 = time.time(); last = t0
    while time.time() - t0 < seconds:
        c = ft.read_data(4096)
        if c: buf.extend(c); last = time.time()
        elif buf and time.time() - last > 2.0: break
        else: time.sleep(0.02)
    return bytes(buf)


def main():
    ft = Ftdi()
    ft.open_from_url(f'ftdi://{LF_VID:#06x}:{LF_PID:#06x}/1')
    ft.set_baudrate(31250)
    ft.set_line_property(8, 1, 'N')
    ft.set_dtr_rts(True, True)
    ft.purge_buffers()
    print('Liquid Foot+ @ 0x87C0, 31250 baud, DTR+RTS asserted\n')

    # 1. passive auto-dump on connect
    print('[passive] listening 6s for auto-dump on connect...')
    d = listen(ft, 6)
    print(f'  -> {len(d)} bytes  first16={d[:16].hex()}  header={"YES" if HDR in d else "no"}\n')
    if HDR in d:
        print('AUTO-DUMP on connect! (LF behaves differently from LR)'); ft.close(); return

    # 2. command framings: CONNECTION_TEST=0x0A, GET_CONFIG=0x04, GET_PRESET=0x05...
    # Try several wrappers since the exact LF wire header is unconfirmed.
    cmds = {
        'conn_test_0A': 0x0A, 'get_config_04': 0x04, 'get_preset_05': 0x05,
        'get_song_06': 0x06, 'get_setlist_07': 0x07, 'get_ia_08': 0x08, 'get_sysex_09': 0x09,
    }
    framings = [
        ('F0 00 00 7A {c} F7',          lambda c: bytes([0xF0,0x00,0x00,0x7A,c,0xF7])),
        ('F0 00 00 7A 00 {c} F7',       lambda c: bytes([0xF0,0x00,0x00,0x7A,0x00,c,0xF7])),
        ('F0 00 00 7A 01 {c} F7',       lambda c: bytes([0xF0,0x00,0x00,0x7A,0x01,c,0xF7])),
        ('F0 00 00 7A {c} 01 F7',       lambda c: bytes([0xF0,0x00,0x00,0x7A,c,0x01,0xF7])),
    ]
    hits = []
    for fname, build in framings:
        print(f'[framing] {fname}')
        for label, c in cmds.items():
            ft.purge_buffers()
            ft.write_data(build(c))
            resp = listen(ft, 2.5)
            flag = 'HEADER' if HDR in resp else ('bytes' if resp else '----')
            print(f'    [{flag:>6}] {label:<14} sent={build(c).hex():<16} -> {len(resp)} bytes {resp[:12].hex()}')
            if resp: hits.append((fname, label, build(c), resp))
            time.sleep(0.2)
        print()
    ft.close()

    if hits:
        print('==== GOT RESPONSE(S) ====')
        for fn, lb, sent, resp in hits:
            print(f'  {fn} / {lb}: sent {sent.hex()} -> {len(resp)} bytes, hdr={"YES" if HDR in resp else "no"}')
    else:
        print('LF silent to all framings -> handshake is more than a single sysex.')
        print('Next: decompile the JAR connect logic, or sniff the live editor session.')


if __name__ == '__main__':
    main()
