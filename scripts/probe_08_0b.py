#!/usr/bin/env python3
"""Probe the live USB loop-def (cmd 0x08) and global-block (cmd 0x0B) responses
so we can map their byte layout for live reads in the editor. Read-only."""
import serial, time, glob, sys

PORT = glob.glob('/dev/cu.usbserial-*')[0]
BAUD = 230400
MODEL = 0x7A

def mk(*body): return bytes([0xF0, 0, 0, MODEL, *body, 0xF7])

def pull(cmd):
    ser = serial.Serial(PORT, BAUD, timeout=0.2); ser.dtr = True; ser.rts = True
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(bytes([0xF0,0,0,MODEL,0x0F,0x0F,0xC9,0,0,0,0,0xF7])); ser.flush()
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(mk(0x0F, 0x0F, cmd)); ser.flush()
    buf = bytearray(); t0=time.time(); last=t0
    while time.time()-t0 < 6:
        n = ser.in_waiting; c = ser.read(n if n else 1)
        if c: buf.extend(c); last=time.time()
        elif buf and time.time()-last > 1.0: break
    ser.close()
    return bytes(buf)

for cmd in (0x08, 0x0B):
    d = pull(cmd)
    fn = f'scripts/ARTIFACTS/usb_cmd_{cmd:02x}.bin'
    open(fn, 'wb').write(d)
    print(f'cmd 0x{cmd:02x}: {len(d)} bytes -> {fn}')
    time.sleep(0.5)
