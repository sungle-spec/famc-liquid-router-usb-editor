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

## 3. Phase 3 — USB write path
**WRITE PROVEN 2026-06-10** (`scripts/lr_usb_write.py`, staged test on scratch #250):
- [x] **No new encoder needed.** The Router accepts its proven **512-byte DIN preset
      packet** (`F0 00 00 7A 00 0A 01 …F7`, built by `splice_preset`) **over USB** once
      the C9 handshake puts it in Editor Mode @230400. The earlier USB-write failure was
      wrong-baud + no-handshake. Device **ACKs each write with `f0 09 f7`**.
- [x] Stage 1 identity write → byte-identical. Stage 2 name `USB TEST` → landed,
      **LCD-confirmed**, only name bytes changed. Stage 3 ch3 trim=7 → one byte changed.
      Stage 4 restore → #250 back to factory default. All surgical, all verified.
- [x] Write-base packets come from a DIN dump (`lr_din_phase1.syx`, 256×512B).
- [x] **Stage 5 — wired into the editor (2026-06-10).** `tx()` now opens the serial port,
      handshakes, sends the packet, reads the ACK (`_usb_open` + `tx(data, ser, …)` under a
      `_usb_lock`). All write endpoints funnel through it. Send to LR / Sync All work over USB.
- [x] **Write-base sourcing:** Connect loads the DIN reference (`lr_din_phase1.syx` — a real
      dump of this device) → `dump_raw`/`dump_msgs`/`dump_map['raw']`/`loopdefs`/ties, then
      overlays live v6 preset state.
- [x] **Loop writes + amp force-off fixed (2026-06-10), hardware-verified via the UI.** RE'd
      two encoder bugs in the cloned DIN editor: (a) `GAIN_FILE_OFF` `0xB8`→`0xBA` (off by 2,
      overlapped loop-g2); (b) loop slot even byte = the v6 byte `(init<<7)|loop_ref`, odd byte
      ignored; (c) amps are bitmaps — on-map `0x141`, off-map `0x142`, not per-amp value bytes.
      name/trim/gains/amps/loops/routing all write surgically and read back correct.
- [x] **Loop-def, global-tie, and Sync-All writes all verified over USB (2026-06-10).**
      Discovered extra USB read commands — cmd `0x08` returns the 30 loop-defs, cmd `0x0B`
      a 751-byte global block (ties at byte `0x70`). Loop-def name+channel writes confirmed
      via cmd-0x08 read-back (fixed channel offsets `0x39`/`0x3B`); tie writes confirmed via
      cmd-0x0B byte `0x70`; Sync-All streams all 440 records on one handshake → device
      matches the reference exactly. **Sync-All caveat: reverts any preset drifted from the
      reference dump** — only use with a fresh reference.
- [x] Gain encoding fixed (2026-06-10): gains are **(hi,lo) pairs at `0xB9`** (was `0xB8`
      + lo-hi — both wrong, caused channel shift/corruption). All 16 channels write exact,
      verified alongside loops. Name-input post-reconnect desync: added a guard in
      `loadPreset` (drop stale dirty snapshot); couldn't reproduce the original heisenbug.
- [x] **Live loop-def + tie read wired in (2026-06-10).** Connect now pulls cmd `0x08`
      (30 loop-defs, raw-ASCII 60-byte records — name/nick/**spill** `0x16`/channel) and cmd
      `0x0B` (global block — ties in byte `0x70`, hi/lo nibble = DIN tie byte-B/byte-C) via
      `usb_pull_aux`, decodes them, and overlays onto the DIN write-base. Loop-def + tie
      panels now reflect the **live device**, not the capture-time reference. Verified by a
      full write→live-read→restore round-trip on loop #30 (`scripts/probe_spill.py`).
- [ ] Scratch presets to tidy later: #256 (trim/gain), #255 (Loop #005). #250 restored clean.

## 4. USB editor UI polish — DONE (2026-06-10)
- [x] Removed the leftover MIDI UI: MIDI port dropdowns + "Refresh Ports", "Get from LR",
      MIDI-interface help. Renamed `connectMidi`→`connectUSB`, alerts → "Connect to the Router".
- [x] Title/docstring → "USB Direct (read/write)", port 5005; dropped the read-only banner.
- [x] Removed all dead MIDI Python (rtmidi, `midi_out/in`, `list_ports`/`open_*`/`_rx_cb`).
- [x] Loop-group slots are now editable + written (RE'd 2026-06-10).

## 4b. UI refinements (user-requested, 2026-06-10) — DONE
- [x] **Live ⇄ Capture-time source toggle** for loop-defs + ties (Loops panel). Both are
      captured at connect (`_din_pristine` = reference, `_live_aux` = live cmd 0x08/0x0B);
      `apply_aux_source()` + `POST /api/aux_source` flip between them with no USB re-pull.
      `_live_aux` is kept current on loop-def/tie writes so the toggle always matches the device.
      Hardware-verified with a live/reference divergence on loop #30 (then restored).
- [x] **Removed** the redundant toolbar 📦 Backup button (only duplicated the card's "Load .syx…").
- [x] **Reset Preset** toolbar button → stages the current preset to factory defaults
      (name `Preset #NNN`, nick `Pre -NNN`, Loop mode, no routes, trim 0, gain 127, no amps,
      empty loop groups), then user Sends. Client-side `resetPresetDefaults()`.
- [x] **Vertical preset selector**: `#ptabs` moved out of `.main` into the `.body` flex row as a
      188px rail between the icon sidebar and the panels; sticky "Presets (256)" header,
      left-border active accent, auto-scrolls the active row into view. After feedback, rows
      tuned for legibility: ~47px tall (padding 13px, line-height 1.6, font 12px, content-box),
      brighter text (`#b4b4b4`) + even-row striping — full names show uncropped. Verified via
      headless-Chrome screenshots.
- [x] **Removed the Raw SysEx card** from Settings (+ its unused `sendRaw` JS) — no longer
      required. The `/api/send_raw` route stays as a harmless debug endpoint.

## 4c. Hardening + commercial roadmap (a16improve review, 2026-06-10) — DONE
External review (`~/Downloads/a16improve/`) → implemented in phases, all verified:
- [x] **P0 security:** localhost bind (`FAMC_HOST` opt-out), CORS allow-list, Origin/Host guard +
      per-process CSRF token on every state-changing POST, `/api/send_raw` gated behind `--debug`,
      Socket.IO vendored (offline). `verify_security.sh` 6/6.
- [x] **P1 reliability:** native `confirm`/`alert` → in-page `uiConfirm`/`uiToast`; dirty ● is now
      a true `current!=pristine` signal (fixes false/stuck dots); status badge driven by a single
      server `conn_state` (GET `/api/state` + socket emit) — matches reality on load + cable pull.
- [x] **P2 UX:** risk-based toolbar colours (red=destructive, green=Send/Connect, neutral=nav),
      256-row preset **search/filter**, **keyboard shortcuts**, ⚡LIVE pill + first-change confirm on
      wiring ties, trim/gain capability legends + trim scale labels (kept device-matching behaviour).
- [x] **§4 commercial:** cross-platform `usb_find_port` (mac/Linux/Windows-FTDI-VID); `LICENSE`
      (MIT + third-party/hardware-risk notice) + one-time in-app risk banner; `tests/` protocol
      round-trip unit tests (15, green); `scripts/eeprom_setup.py` guided wizard (backup/verify/
      revert, dry-run default); `packaging/famc_editor.spec` + browser auto-open.
- [ ] **§4 partial — needs the user / other OS:** verify Windows/Linux port discovery + EEPROM
      step on real hardware; build + **sign/notarize** the PyInstaller app per-OS; run `eeprom_setup`
      against a live device (only exercised dry-run here).
- [ ] **§4.4 Web Serial — consciously DEFERRED.** A zero-backend Chrome Web Serial rewrite would
      reimplement the whole protocol in JS and contradicts the backend we just hardened. It's the
      long-term "no install, no server, P0 evaporates" path, but a separate project — not this pass.

## 5. Housekeeping
- [x] **Old repo pruned (non-destructively) 2026-06-10.** Chose to keep the `usb-midi`
      branch as a research archive and add a pointer instead of deleting it. Both `main`
      and `usb-midi` READMEs of `famc-liquid-router-a16-editor` now carry an archive note:
      the USB-direct editor has moved here; that repo stays the MIDI/DIN editor.
- [ ] **Post `FORUM_POST.md`** to the Fractal/FAMC forum — *deferred.* Post is finished
      and ready; it's a manual publish (needs a forum login the editor can't do), so the
      user will paste it when ready.
- [ ] Both devices are at PID `0x6015` (working state). EEPROM backups in
      `scripts/ARTIFACTS/` if a revert is ever needed.

## 6. Global device settings + rig docs (2026-06-12)
- [x] **Official manual read end-to-end** (`<local folder>/
      liquidrouter.pdf`): Global Menu pp. 34–38, full MIDI Implementation chart pp. 49–52
      (loops switch via CC#37–68 by slot / **CC#71–100 by definition**; PC + CC#0 bank;
      amps CC#17–20; gain CC#1–16; trim CC#21–36). Chart now mirrored in
      `USER_GUIDE.md` appendix + `docs/RIG_SETUP.md`.
- [x] **Global block (cmd `0x0B`) mapped by static analysis:** it's the nibble-decoded
      DIN cmd=`0E` record at `0x02C780` (4/249 byte diffs, runtime counters). Sysex ID
      (=122 anchor) at `0x06`, **MIDI channel at `0x69`** (0-indexed; this device ch 15).
      Layout table added to `USB_DIRECT_MAC.md`.
- [x] **MIDI channel editable in the editor:** `decode/apply_global_config()` +
      `/api/global_config` + Settings → *Global Device Settings* card (write-on-change,
      session-confirm, same cmd=`0E` record write as the ties). Connect now overlays the
      live MIDI channel into the write-base so a ties write can't revert a front-panel
      channel change. 8 new protocol tests (23 green).
- [ ] **Probe pending (needs hardware):** run `scripts/probe_global.py` and confirm `0x69`
      moves with the front-panel MIDI-channel setting; then optionally map the unprobed
      neighbours (`0x6A–0x6F`: Sync ID / Net End / Allow MIDI CMDS / MIDI THRU;
      `0x71–0x80`: per-channel gain CC#s) and promote any of them to the card.
- [x] **`docs/RIG_SETUP.md`:** worked recipe — guitar in (front jack), 14 pedal loops on
      channels 2–15 (defined loops 2–15 → **CC#72–85**), output on Send 16, one
      Loop/Switcher preset using all 16 Group-1 slots.

## 7. Desktop builds — mac/Linux/Windows (2026-07-11)
- [x] **CI matrix** `.github/workflows/build.yml`: macos-14 (arm64) / ubuntu-22.04 /
      windows-2022, Python 3.11, `pytest` gate, PyInstaller one-dir build, artifacts
      always; pushing a `v*` tag publishes a GitHub Release with all three archives.
      The binaries run the identical `app.py` — server + browser auto-open (1:1 web UI).
- [x] **Spec hardened** (`packaging/famc_editor.spec`): ROOT from `SPECPATH` (build from
      anywhere), version parsed from `APP_VERSION` in app.py into the mac bundle plist,
      output renamed `famc-lr-editor`, one-dir wording fixed.
- [x] **app.py frozen-app fixes:** `APP_VERSION` (in `/api/state` + startup log);
      `FAMC_PORT` now read once and the CSRF/origin allow-lists derive from it (was
      hardcoded `:5005` — custom ports 403'd every write); second launch fronts the
      already-running instance instead of dying silently; clear error if the port is
      owned by another app. `docs/BUILDING.md` documents everything.
- [ ] **Manual (needs machines/identities):** codesign+notarize the mac .app, optionally
      sign the Windows .exe; verify Windows/Linux against a live Router (port discovery +
      EEPROM step); add a `macos-13` matrix entry if an Intel-mac build is wanted; app
      icons (none exist) are a cosmetic follow-up.
- [x] **Split out (2026-07-12):** all packaging/CI moved to the separate
      [famc-liquid-router-desktop](https://github.com/sungle-spec/famc-liquid-router-desktop)
      repo (spec + workflow + BUILDING.md); this repo is the web editor only. Its CI checks
      this repo out as `./src`. Both repos are currently PRIVATE, so the desktop CI needs a
      `SRC_REPO_TOKEN` secret (fine-grained PAT, Contents:read on this repo) — or make the
      repos public (also lifts the 10× macOS-minutes billing and the parked artifact quota
      pressure).

---

## Reference state (where we left off)
- **`app.py` is a full one-cable USB read/write editor** (port 5005). v6 format fully
  mapped; every per-preset field writes correctly and surgically. The original MIDI
  editor (other repo) is untouched. Remaining: ties/loop-def write verification, Sync-All,
  housekeeping.
- Matched reference dumps committed: `lr_v6_phase1`/`lr_din_phase1` (this device, real
  presets) and `lr_v6_tg`/`lr_din_tg` (preset 256 with distinctive trim/gain/amp values).
  `lr_din_phase1.syx` is the editor's **write-base reference**.
- Step-2 + write snapshots: `scripts/ARTIFACTS/step2_*.bin` — pair with
  `scripts/step2_diff.py`; write harness `scripts/lr_usb_write.py`.
- Protocol capture from the live LF+ Editor: `scripts/ARTIFACTS/lf_protocol_capture.txt`.
- **Scratch presets hold test data:** #256 (ch3 trim=10, ch7 gain=104) and #255
  (GRP-1 slot-1 = Loop #005, init OFF). #250 is clean. Clear via the editor or front panel.
- **Device gotcha:** to leave any front-panel menu, *hold EXIT* (3-5s). The Menu
  chord drops into `main - menu / A16 Ver 1.16` which only exits via hold-EXIT.
