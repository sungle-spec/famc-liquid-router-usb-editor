#!/usr/bin/env python3
"""
Replay the REAL FAMC handshake reverse-engineered from the LF+ editor JAR
(MidiFootController.SendMsg(II) + tableswitch).

Wire format (12 bytes):
    F0 00 00 <sysId> 00 <CMD+5> 02 <arg hi-nibbles x4> F7
  CONNECTION_TEST: CMD=10 -> byte[5]=0x0F
  GET_CONFIG     : CMD=4  -> byte[5]=0x09
  GET_PRESET(n)  : CMD=5  -> byte[5]=0x0A, arg=n

sysId defaults to 0x7F (broadcast) in the editor. We also try 0x7A (the ID
seen in LR dumps). Works on either transport: pyftdi (custom PID) or pyserial
(native /dev/cu.usbserial).

Usage:
    python scripts/famc_handshake.py lf      # Liquid Foot via pyftdi @ 0x87C0
    python scripts/famc_handshake.py lr      # Liquid Router via /dev/cu.usbserial
"""
import sys, time, glob


def famc_msg(cmd, arg=0, sysid=0x7F):
    wire = cmd + 5
    return bytes([0xF0, 0x00, 0x00, sysid, 0x00, wire, 0x02,
                  (arg >> 12) & 0xF, (arg >> 8) & 0xF, (arg >> 4) & 0xF, arg & 0xF, 0xF7])


HDR = bytes([0xF0, 0x00, 0x00])
TESTS = [
    ('CONNECTION_TEST 7F', famc_msg(10, 0, 0x7F)),
    ('GET_CONFIG 7F',      famc_msg(4, 0, 0x7F)),
    ('GET_PRESET0 7F',     famc_msg(5, 0, 0x7F)),
    ('CONNECTION_TEST 7A', famc_msg(10, 0, 0x7A)),
    ('GET_CONFIG 7A',      famc_msg(4, 0, 0x7A)),
    ('GET_PRESET0 7A',     famc_msg(5, 0, 0x7A)),
]


def run_ftdi(pid):
    from pyftdi.ftdi import Ftdi
    for p in range(0x87C0, 0x87D0):
        try: Ftdi.add_custom_product(0x0403, p)
        except ValueError: pass
    ft = Ftdi(); ft.open_from_url(f'ftdi://0x0403:{pid:#06x}/1')
    ft.set_baudrate(31250); ft.set_line_property(8, 1, 'N'); ft.set_dtr_rts(True, True); ft.purge_buffers()
    def listen(s):
        buf=bytearray(); t0=time.time(); last=t0
        while time.time()-t0<s:
            c=ft.read_data(4096)
            if c: buf.extend(c); last=time.time()
            elif buf and time.time()-last>2: break
            else: time.sleep(0.02)
        return bytes(buf)
    def send(m): ft.purge_buffers(); ft.write_data(m)
    return send, listen, ft.close


def run_serial(port):
    import serial
    ser = serial.Serial(port, 31250, timeout=0.2); ser.dtr=True; ser.rts=True; time.sleep(0.2); ser.reset_input_buffer()
    def listen(s):
        buf=bytearray(); t0=time.time(); last=t0
        while time.time()-t0<s:
            n=ser.in_waiting; c=ser.read(n if n else 1)
            if c: buf.extend(c); last=time.time()
            elif buf and time.time()-last>2: break
        return bytes(buf)
    def send(m): ser.reset_input_buffer(); ser.write(m); ser.flush()
    return send, listen, ser.close


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else 'lf'
    if which == 'lf':
        send, listen, close = run_ftdi(0x87C0); label='Liquid Foot+ (pyftdi 0x87C0)'
    else:
        port = (glob.glob('/dev/cu.usbserial-*') or [None])[0]
        if not port: print('no /dev/cu.usbserial-*'); sys.exit(2)
        send, listen, close = run_serial(port); label=f'Liquid Router ({port})'
    print(f'{label} @ 31250 baud — replaying real FAMC handshake\n')
    hits=[]
    # passive first
    print(f'[passive] {len(listen(3))} bytes')
    for name, msg in TESTS:
        send(msg); resp = listen(4)
        flag='REPLY!' if resp else '----'
        print(f'  [{flag:>6}] {name:<20} sent={msg.hex()} -> {len(resp)} bytes  {resp[:20].hex()}')
        if resp: hits.append((name,msg,resp))
        time.sleep(0.3)
    close()
    print()
    if hits:
        print('==== DEVICE RESPONDED ====')
        for n,m,r in hits: print(f'  {n}: {len(r)} bytes, starts {r[:8].hex()}')
    else:
        print('No reply. Either delivery must go via the MIDI subsystem, or sysId/arg differ.')


if __name__ == '__main__':
    main()
