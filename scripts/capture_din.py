#!/usr/bin/env python3
"""Capture a DIN Full MIDI Dump from the USB-MIDI interface into a .syx file.
Listens on MIDI input port 0, accumulates sysex until idle, saves concatenated bytes."""
import sys, time
import rtmidi
from pathlib import Path

seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 90
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path('scripts/ARTIFACTS/lr_din_phase1.syx')
STATUS = Path('scripts/ARTIFACTS/capture_din_status.txt')
PORT = 0

mi = rtmidi.MidiIn()
mi.open_port(PORT)
mi.ignore_types(sysex=False, timing=True, active_sense=True)

# Drain any leftover/buffered MIDI from prior partial dumps so it can't
# pollute this capture.
_t = time.time()
while time.time() - _t < 1.5:
    mi.get_message()
    time.sleep(0.005)

buf = bytearray()
msgcount = 0
t0 = time.time()
last_rx = None
last_status = 0
while time.time() - t0 < seconds:
    m = mi.get_message()
    if m:
        data, _dt = m
        if data and data[0] == 0xF0:
            buf.extend(data); msgcount += 1; last_rx = time.time()
    else:
        time.sleep(0.002)
    if time.time() - last_status >= 1.0:
        STATUS.write_text(f"t={time.time()-t0:.0f}s msgs={msgcount} bytes={len(buf)}\n")
        last_status = time.time()
    # stop ~3s after the last message, but ONLY once we have a full dump
    # (>=430 msgs) — avoids premature exit on stray/partial bursts.
    if last_rx and time.time() - last_rx > 3.0 and msgcount >= 430:
        break
mi.close_port()
OUT.write_bytes(bytes(buf))
STATUS.write_text(f"DONE msgs={msgcount} bytes={len(buf)} saved={OUT}\n")
