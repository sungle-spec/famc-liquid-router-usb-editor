#!/usr/bin/env python3
"""Open the native VCP port, listen, write incremental status. For coordinated
manual-dump testing. Read-only."""
import sys, time, glob
from pathlib import Path
import serial

ART = Path(__file__).parent / 'ARTIFACTS'
ART.mkdir(exist_ok=True)
STATUS = ART / 'vcp_listen_status.txt'
OUT = ART / 'vcp_listen_dump.bin'
HDR = bytes([0xF0, 0x00, 0x00, 0x7A])

seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 60
port = (glob.glob('/dev/cu.usbserial-*') or [None])[0]
if not port:
    STATUS.write_text('NO PORT\n'); sys.exit(2)

ser = serial.Serial(port, 31250, timeout=0.2)
ser.dtr = True
ser.rts = True
buf = bytearray()
t0 = time.time(); last_status = 0
while time.time() - t0 < seconds:
    n = ser.in_waiting
    chunk = ser.read(n if n else 1)
    if chunk:
        buf.extend(chunk)
    if time.time() - last_status >= 1.0:
        STATUS.write_text(f't={time.time()-t0:.0f}s bytes={len(buf)} header={"YES" if HDR in buf else "no"} first16={bytes(buf[:16]).hex()}\n')
        last_status = time.time()
ser.close()
OUT.write_bytes(bytes(buf))
STATUS.write_text(f'DONE bytes={len(buf)} header={"YES" if HDR in buf else "no"} f0={buf.count(0xF0)} first32={bytes(buf[:32]).hex()}\n')
