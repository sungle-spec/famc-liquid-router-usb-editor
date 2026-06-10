/*
 * sniff_lf.d - capture the LF+ Editor's serial traffic to/from the Liquid Foot.
 *
 * Filters to syscalls on the /dev/cu.usbserial port only, both directions,
 * and hex-dumps the bytes. This reveals the real connect handshake, baud-level
 * framing (the bytes, not the baud), and dump request/response format.
 *
 * Run:
 *   sudo dtrace -s scripts/sniff_lf.d -o scripts/ARTIFACTS/lf_capture.txt
 * Then in the LF+ Editor: toggle CONNECT off/on, and pull a preset/dump.
 * Ctrl-C to stop. (If it errors about SIP/privileges, tell Claude.)
 */
#pragma D option quiet
#pragma D option switchrate=20hz
#pragma D option bufsize=8m

syscall::write*:entry
/execname == "LF+ Editor" && fds[arg0].fi_pathname != NULL &&
 strstr(fds[arg0].fi_pathname, "usbserial") != NULL && arg2 > 0 && arg2 <= 8192/
{
    printf("\n>>> WRITE %d bytes\n", arg2);
    tracemem(copyin(arg1, arg2), 8192, arg2);
}

syscall::read*:entry
/execname == "LF+ Editor" && fds[arg0].fi_pathname != NULL &&
 strstr(fds[arg0].fi_pathname, "usbserial") != NULL/
{
    self->rbuf = arg1;
}

syscall::read*:return
/execname == "LF+ Editor" && self->rbuf != 0 && arg0 > 0 && arg0 <= 8192/
{
    printf("\n<<< READ %d bytes\n", arg0);
    tracemem(copyin(self->rbuf, arg0), 8192, arg0);
    self->rbuf = 0;
}

syscall::read*:return
/self->rbuf != 0/
{
    self->rbuf = 0;
}
