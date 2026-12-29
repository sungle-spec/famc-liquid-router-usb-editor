# Hardware checklist: audit fixes

A short check of the audit's USB changes on a real Liquid Router. None of it has been run yet; the
automated tests use no hardware.

**Before you start:** have a recent `.syx` backup you could restore, taken over MIDI (Menu →
Utility → Full MIDI Dump). Use a spare preset for writes; the steps below use 250.

## 1. First run with no Router

- [ ] With the Router unplugged, start the editor. It shows 256 presets and "not connected".
- [ ] Restore .syx is greyed out and does nothing when clicked.
- [ ] Send to LR, a wiring tie and the MIDI channel each say to connect first.
- [ ] Plug the Router in but don't click Connect. Send to LR still says to connect first.

## 2. Connect and send

- [ ] Click Connect. It says "connected", and preset names match the Router.
- [ ] Restore .syx is still greyed out.
- [ ] Change preset 250's nick name and send it. The page reports success, and the Log tab shows
      `f009f7` in the reply.
- [ ] Reselect preset 250 on the Router. The new name shows.
- [ ] Change a loop's nick name, one safe wiring tie and the MIDI channel, then change each back. Each
      one reports success and shows `f009f7` in the Log tab.

If a change reaches the Router but the page says it failed, copy the Log line. It means that kind of
write gets a different or slower reply, and the new check is too strict for it.

## 3. Recovery after a failed open

- [ ] While connected, open the Router's serial port in another program, or unplug the cable just as
      you click Send. The page reports a failure and does not hang.
- [ ] Close the other program or plug the cable back in, click Connect, and send again. It works
      without restarting the editor.

## 4. Gain range

- [ ] The gain faders for channels 7–14 stop at 127.
- [ ] On preset 250, send channel 7 at 0, then 64, then 127. After each one, reselect the preset and
      check the value on the Router. (An older note says the screen shows 0 as "001".)
- [ ] Click Connect again. Channel 7 reads back as sent, and channels 8–14 have not changed.

## Result

| Date | Computer and OS | Router firmware | Sections passed | Notes |
|---|---|---|---|---|
| | | | | |
