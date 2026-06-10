#!/usr/bin/env python3
"""One controlled probe to locate the spill byte in the live cmd-0x08 loop-def
record. Toggles loop #30 (idx 29, unused) spill ON, reads back, finds the byte
that changed, then restores spill OFF. Fully reversible."""
import sys, time, glob, serial
sys.path.insert(0, '.')
import app

IDX = 29  # loop #30, unused
PORT = glob.glob('/dev/cu.usbserial-*')[0]

def pull08():
    ser = serial.Serial(PORT, 230400, timeout=0.2); ser.dtr=True; ser.rts=True
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(bytes([0xF0,0,0,0x7A,0x0F,0x0F,0xC9,0,0,0,0,0xF7])); ser.flush()
    time.sleep(0.3); ser.reset_input_buffer()
    ser.write(bytes([0xF0,0,0,0x7A,0x0F,0x0F,0x08,0xF7])); ser.flush()
    buf=bytearray(); t0=time.time(); last=t0
    while time.time()-t0<6:
        n=ser.in_waiting; c=ser.read(n if n else 1)
        if c: buf.extend(c); last=time.time()
        elif buf and time.time()-last>1.0: break
    ser.close(); return bytes(buf)

app.load_bytes(open(app.DIN_REFERENCE,'rb').read())
REC=60

before = pull08()
rec_before = before[IDX*REC:(IDX+1)*REC]

# spill ON
_, pkt_on = app.splice_loopdef(app.dump_raw, IDX, {'spill': True})
print('write spill ON:', app.tx(pkt_on))
time.sleep(0.4)
after = pull08()
rec_after = after[IDX*REC:(IDX+1)*REC]

diffs = [(i, rec_before[i], rec_after[i]) for i in range(REC) if rec_before[i]!=rec_after[i]]
print('changed bytes (off->on):', [(hex(i),hex(a),hex(b)) for i,a,b in diffs])

# restore spill OFF
_, pkt_off = app.splice_loopdef(app.dump_raw, IDX, {'spill': False})
print('restore spill OFF:', app.tx(pkt_off))
time.sleep(0.4)
restored = pull08()
rec_rest = restored[IDX*REC:(IDX+1)*REC]
print('fully restored:', rec_rest == rec_before)
