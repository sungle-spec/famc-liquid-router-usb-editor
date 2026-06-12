#!/usr/bin/env python3
"""Confirm where each Global-menu setting lives in the cmd-0x0B global block.

Read-only differ: pulls the 751-byte global block (USB get-command 0x0B), asks
you to change ONE Global-menu setting on the front panel (e.g. MIDI channel),
pulls again and reports which decoded offsets changed. Repeat for as many
settings as you like; each round re-baselines.

Expected (from static analysis of the bundled reference):
    0x06  Sysex ID        (this device: 0x7A = 122, the factory default)
    0x69  MIDI channel    (this device: 0x0E → channel 15 if 0-indexed)
    0x70  wiring ties     (already decoded/written by the editor)

Usage:  python scripts/probe_global.py
The device must be on its NORMAL preset screen for each pull — after editing a
Global setting, SAVE it and hold EXIT until the normal screen returns, THEN
press Enter here.
"""
import serial, time, glob, sys

PORT_GLOB = '/dev/cu.usbserial-*'
BAUD = 230400
MODEL = 0x7A

def mk(*body): return bytes([0xF0, 0, 0, MODEL, *body, 0xF7])

def pull_global():
    ports = glob.glob(PORT_GLOB)
    if not ports:
        sys.exit('No /dev/cu.usbserial device — Router plugged in and at PID 0x6015?')
    ser = serial.Serial(ports[0], BAUD, timeout=0.2); ser.dtr = True; ser.rts = True
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(bytes([0xF0,0,0,MODEL,0x0F,0x0F,0xC9,0,0,0,0,0xF7])); ser.flush()
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(mk(0x0F, 0x0F, 0x0B)); ser.flush()
    buf = bytearray(); t0 = time.time(); last = t0
    while time.time() - t0 < 6:
        n = ser.in_waiting; c = ser.read(n if n else 1)
        if c: buf.extend(c); last = time.time()
        elif buf and time.time() - last > 1.0: break
    ser.close()
    return bytes(buf)

def diff(a, b):
    n = min(len(a), len(b))
    out = [(i, a[i], b[i]) for i in range(n) if a[i] != b[i]]
    if len(a) != len(b):
        print(f'  (length changed: {len(a)} → {len(b)})')
    return out

def main():
    base = pull_global()
    if not base:
        sys.exit('Empty response — is the device on its normal preset screen? '
                 'Press [sel]/hold EXIT to leave any menu and retry.')
    print(f'Baseline: {len(base)} bytes.')
    print(f'  0x06 (Sysex ID?)     = {base[0x06]} ({base[0x06]:#04x})')
    print(f'  0x69 (MIDI channel?) = {base[0x69]} ({base[0x69]:#04x})')
    rnd = 0
    while True:
        rnd += 1
        print(f'\n── Round {rnd} ─────────────────────────────────────────────')
        print('On the device: MAIN MENU → Global, change ONE setting (e.g. MIDI')
        print('channel), SAVE it, then hold EXIT back to the normal preset screen.')
        try:
            ans = input('Which setting did you change? (name, or "q" to quit): ').strip()
        except EOFError:
            break
        if ans.lower() in ('q', 'quit', 'exit', ''):
            break
        cur = pull_global()
        if not cur:
            print('  Empty response — device not on normal screen? Round skipped.')
            continue
        changes = diff(base, cur)
        if not changes:
            print(f'  No bytes changed for "{ans}" — was the change SAVEd?')
            continue
        print(f'  "{ans}" changed {len(changes)} byte(s):')
        for off, old, new in changes:
            print(f'    offset {off:#06x}: {old:#04x} → {new:#04x}  ({old} → {new})')
        base = cur
    print('\nDone. Update GLOBAL_CFG offsets in app.py with any confirmed values.')

if __name__ == '__main__':
    main()
