# TODO — next session

Picking up after Phase 2 (read-only USB editor) is built and validated at the API
level. Full context in [USB_DIRECT_MAC.md](USB_DIRECT_MAC.md).

**Gotcha to remember:** the Router only answers the USB handshake from its **normal
preset screen**. If a connect returns 0 bytes, press **[sel]** on the device to exit
Editor Mode / any menu, then retry.

---

## 1. Visually verify the Phase 2 read editor  *(DONE 2026-06-10)*
- [x] `python app.py` → http://localhost:5005 → **Connect** → 256 presets load.
- [x] Names, preset list, routing, **trims (ch3=10)** and **gains (ch7=104)** all
      verified correct against the device. Read path validated end-to-end.

## 2. Finish the v6 field map  *(DONE 2026-06-10)*
Done via `scripts/step2_diff.py` (front-panel before/after USB diffs — no write
cable). All snapshots saved under `scripts/ARTIFACTS/step2_*.bin`.
- [x] **Amps** (byte **155**): HIGH nibble = Force-ON bitmap, LOW = Force-OFF
      bitmap, bit (amp-1); neither = Do Nothing. Validated on/off/on/off=0x5a.
- [x] **Loop-groups**: GRP 1 = `[55:71]`, GRP 2 = `[71:87]`, 16 slots × 1 byte,
      slot = `(init<<7) | loop_ref` (0=empty, 1-30=Loop #NNN). Both halves
      confirmed on preset 255 (Loop #005 on=0x85 / off=0x05).
- [x] **`0x80` block** mystery solved — it *is* the GRP-1 slot region; 0x80 = an
      empty slot with the init flag set. No separate field.
- [ ] *(low priority)* gain value-units and `[103:250]` (appears unused) still open.

## 3. Phase 3 — USB write path  *(the big one)*
- [ ] **RE the write packet.** The captured editor writes are
      `F0 00 00 7A 00 <type> 01 … F7` (types 01/09/0A seen) — see
      `scripts/ARTIFACTS/lf_protocol_capture.txt`. Work out the write-record layout
      (it should mirror the 250-byte read record fields).
- [ ] **Build a v6 write encoder** (editor model → write packet) in `app.py`.
- [ ] **Replay-test on preset 256** over USB directly (no MIDI cable needed — USB write
      is host→device on the same serial link). Verify by re-reading via v6 **and** the
      device LCD. Start with a name change (safest, easy to confirm).
- [ ] If naive write doesn't take: bracket FTDI params / check for a save/commit
      command (the editor capture shows the full write sequence to mimic).
- [ ] **Wire writes into the editor:** re-enable `tx()`, un-grey Save/Send buttons,
      drop the read-only banner once proven.
- [ ] **Restore preset 256** to empty afterwards (it currently holds test values).

## 4. USB editor UI polish
- [ ] Remove/hide the leftover MIDI UI: file **Browse .syx**, **Receive from LR**, and
      the MIDI port dropdowns in Settings (USB connect needs none of them).
- [ ] Relabel header/title to "USB Direct"; update the `app.py` top docstring (still
      reads "v11" with DIN notes).
- [ ] Label **loops** and **amps** panels as "not yet available over USB" until mapped.
- [ ] Clear read-only banner while in Phase 2.

## 5. Housekeeping
- [ ] Decide whether to **prune the USB files from the old repo**
      (`famc-liquid-router-a16-editor`, branch `usb-midi`) now that they live here.
      They're currently duplicated (old repo = research archive).
- [ ] Post `FORUM_POST.md` to the Fractal/FAMC forum (LF+ Editor on Apple Silicon).
- [ ] Both devices are at PID `0x6015` (working state). EEPROM backups in
      `scripts/ARTIFACTS/` if a revert is ever needed.

---

## Reference state (where we left off)
- Read editor **works and is visually verified** end-to-end; the **v6 format is now
  fully mapped** (name/nick/mode/routing/gains/trims/amps/loop-groups). Phase 3
  (writes) is the only remaining development work.
- Matched reference dumps committed: `lr_v6_phase1`/`lr_din_phase1` (defaults) and
  `lr_v6_tg`/`lr_din_tg` (preset 256 with distinctive trim/gain/amp values).
- Step-2 mapping snapshots: `scripts/ARTIFACTS/step2_*.bin` (before, amp_base,
  loop255_test, loop255_initoff) — pair with `scripts/step2_diff.py`.
- Protocol capture from the live LF+ Editor: `scripts/ARTIFACTS/lf_protocol_capture.txt`.
- `app.py` here = read-only; the original MIDI editor (other repo) is untouched.
- **Scratch presets hold test data:** #256 (ch3 trim=10, ch7 gain=104) and #255
  (GRP-1 slot-1 = Loop #005, init OFF). Clear on the front panel or in Phase 3.
- **Device gotcha:** to leave any front-panel menu, *hold EXIT* (3-5s). The Menu
  chord drops into `main - menu / A16 Ver 1.16` which only exits via hold-EXIT.
