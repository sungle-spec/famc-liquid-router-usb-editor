# FAMC Liquid Router A‑16 USB Editor — Improvement Plan & UAT

**Repo:** `sungle-spec/famc-liquid-router-usb-editor` (private)
**Reviewed:** live editor at `http://localhost:5005/` + all repo docs + `app.py` (2895 lines)
**Reviewer findings date:** 2026‑06‑10
**Firmware under test:** A‑16 v1.89 · device `/dev/cu.usbserial-LRXMUURQ`

This document is ordered so you can execute top‑to‑bottom. Each item has: **what**, **why**, **risk if ignored**, **fix**, **effort**. Code for the P0/P1 items ships alongside this file (`app_patches/`).

---

## 0. Context — what this project actually is

Don't lose sight of the achievement when reading the criticism below: you reverse‑engineered the USB protocol of a discontinued product (FAMC is gone), cracked the 230400‑baud framing, the v6 250‑byte preset record, the DIN 512‑byte write packet, the loop‑def (cmd 0x08) and global‑tie (cmd 0x0B) blocks, and fixed three inherited encoder bugs — all hardware‑verified. The read/write path round‑trips. That is the hard part and it's done.

The gap between "works on my bench" and "commercially viable" is almost entirely **safety, distribution, and trust**, not protocol work. That's what this plan targets.

---

## 1. Severity P0 — Security (fix before anyone else runs this)

### 1.1 Server binds to `0.0.0.0` (entire network), not localhost
- **Where:** `app.py:2895` — `socketio.run(app, host='0.0.0.0', port=5005, …)`
- **Why it's wrong:** `0.0.0.0` listens on every network interface. On a venue/studio/hotel Wi‑Fi, **anyone on the same network** can reach `http://<your-ip>:5005/`, read your entire rig (all 256 presets, names, routing), and — because the write endpoints need no auth — **push writes to your hardware**. The README/User Guide both say "localhost" everywhere, so this is also a docs/behaviour mismatch.
- **Risk if ignored:** Remote read/write of a musician's live rig over shared Wi‑Fi. For a commercial tool this is a disclosable vulnerability.
- **Fix:** bind `127.0.0.1`. (Patch in `app_patches/01_bind_localhost.md`.)
- **Effort:** 1 line.

### 1.2 `cors_allowed_origins='*'` on the Socket.IO server
- **Where:** `app.py:747` — `socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')`
- **Why it's wrong:** Combined with the unauthenticated REST API, **any website you visit in the same browser** can open a WebSocket / issue `fetch()` calls to `localhost:5005` and drive the editor — read presets, trigger `Sync All` (destructive), write presets. This is the classic "local web server + permissive CORS" DNS‑rebinding / CSRF class of bug. I confirmed from the page that `fetch('/api/log')` succeeds with no token.
- **Risk if ignored:** A malicious page open in another tab can brick presets while you're gigging.
- **Fix:** restrict origins to `http://127.0.0.1:5005` and `http://localhost:5005`; add an `Origin`/`Host` allow‑list guard on every state‑changing route; add a per‑session CSRF token minted into the page and required on POSTs. (Patch in `app_patches/02_cors_and_csrf.md`.)
- **Effort:** ~40 lines, mechanical.

### 1.3 `/api/send_raw` is a live arbitrary‑bytes‑to‑hardware endpoint
- **Where:** `app.py:958` (`@app.route('/api/send_raw', …)`). TODO.md calls it "a harmless debug endpoint" — it is **not** harmless when reachable per 1.1/1.2.
- **Why it's wrong:** It lets a caller send arbitrary serial frames to the device. With network binding + open CORS, that's remote arbitrary device control.
- **Fix:** gate it behind a `--debug` launch flag (off by default) **and** the CSRF/origin guard. (Patch in `app_patches/02_cors_and_csrf.md`.)
- **Effort:** ~8 lines.

> Items 1.1–1.3 are a single coherent fix: **localhost‑only + origin allow‑list + CSRF token + debug‑gated raw endpoint.** Ship them together.

---

## 2. Severity P1 — Reliability & data‑integrity

### 2.1 Native `confirm()` / `alert()` freeze the renderer
- **Observed:** clicking **Revert** fired a native `confirm()`; the whole tab became unresponsive to automation until the dialog was answered. The client uses **5 `confirm()` and 15 `alert()`** calls.
- **Why it matters:** native modals block the JS event loop and the Socket.IO heartbeat. On a destructive flow (`Sync All`) a blocked tab during a serial write is exactly when you don't want the UI frozen. They're also un‑themable and untestable.
- **Fix:** replace with a small in‑page modal/toast (provided: `app_patches/03_modal_and_toast.js` — drop‑in, no dependencies). Map `confirm()`→`uiConfirm()` (returns a Promise), `alert()`→`uiToast()`.
- **Effort:** ~1 hr to swap call sites.

### 2.2 Unreliable "dirty" (●) flag — false positives
- **Observed:** preset **001 showed the ● dirty dot on a fresh load** with no edit from me. After reverting preset **010**, its routing cleared but the **● stayed**. So the dot doesn't reliably mean "has unsaved edits."
- **Why it matters:** This is the single most important signal in a hardware editor — it's the user's answer to "is what I'm about to Send different from the device?" If it cries wolf, users learn to ignore it, then lose edits or Send stale data.
- **Likely cause:** the dirty snapshot is set on preset *load/normalisation* (decode → re‑encode round‑trip differs by a byte) rather than on a genuine user mutation; and Revert clears the staged data without clearing the dirty marker.
- **Fix:** compute dirty as a deep compare of `current` vs `pristine` *per field*, set only on real input events, and clear it inside the Revert handler. (Guidance + reference diff helper in `app_patches/04_dirty_state.md`.)
- **Effort:** ~2 hrs; needs a look at the client state model I couldn't fully read.

### 2.3 Status badge contradicts the log
- **Observed:** header reads **"NOT CONNECTED / no dump loaded"** while the activity log shows **"USB Direct: 256 live presets from /dev/cu.usbserial-LRXMUURQ"** loaded at startup.
- **Why it matters:** the badge is the user's at‑a‑glance "am I about to write to live hardware?" indicator. If it's wrong, every Send is a guess.
- **Fix:** drive the badge from a single source of truth (the server connection state echoed over Socket.IO), not from two independent flags. (Notes in `app_patches/05_status_badge.md`.)
- **Effort:** ~1 hr.

### 2.4 `socket.io` client loaded from `cdnjs`
- **Where:** the inline page loads `https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.min.js`.
- **Why it matters:** this is a **gig/studio tool that runs offline next to a rack.** No internet = no Socket.IO client = the editor silently degrades (live updates/progress events die). One CDN hiccup and a paying user thinks the app is broken.
- **Fix:** vendor the file and serve it from Flask at `/vendor/socket.io.min.js`. (Patch + download step in `app_patches/06_vendor_socketio.md`.)
- **Effort:** 15 min.

---

## 3. Severity P2 — UX / safety‑ergonomics

### 3.1 Toolbar colour semantics are inverted vs. real risk
- **Observed:** `Clear Settings`, `Reset Preset`, `Presets`, `Define Loops`, `Settings` all share the **same red "danger" styling** — but `Presets`/`Define Loops`/`Settings` are just **navigation** (harmless), while the genuinely destructive `Sync All` (rewrites all 256 device presets) is **blue**.
- **Fix:** reserve red for destructive+confirmed actions (`Clear`, `Reset`, `Sync All`); make nav buttons neutral. (CSS in `app_patches/07_button_semantics.css`.)
- **Effort:** 20 min.

### 3.2 "Wiring ties transmit immediately" breaks the explicit‑Send model
- **Observed:** the whole app is edit‑locally‑then‑Send, **except** the four Unbuffered Wiring Tie dropdowns, whose own caption says they "transmit immediately to the device." A user who's internalised "nothing happens until Send" gets surprised.
- **Fix:** badge those four controls visually as "live" (provided as a small "⚡ live" pill) and/or gate them behind `uiConfirm()`. (Notes in `app_patches/08_live_ties.md`.)
- **Effort:** 30 min.

### 3.3 No preset search / jump in a 256‑row list
- **Observed:** 256 presets, no search box, no jump‑to‑number. Reaching #137 is a scroll marathon.
- **Fix:** add a type‑to‑filter input in the sticky rail header (filters by number, full name, nick). (Drop‑in component: `app_patches/09_preset_search.js`.)
- **Effort:** 45 min — high value, cheap.

### 3.4 No keyboard shortcuts
- **Observed:** no global key handler at all. Confirmed `window.onkeydown` is null.
- **Fix:** add prev/next preset (↑/↓ or `[`/`]`), Send (⌘/Ctrl+Enter, with confirm), Save JSON (⌘/Ctrl+S), search focus (`/`). (Drop‑in: `app_patches/10_keyboard_shortcuts.js`.)
- **Effort:** 45 min.

### 3.5 Channel‑capability legends missing
- **Observed:** Trim says "channels 3–16", Gain "channels 7–14", ch1–2 greyed — with no on‑page reason. The Device page already proves you know how to do a colour key.
- **Fix:** one caption line per panel: *"Channels 1–2 have no trim hardware; trim applies 3–16"* / *"Only Sends 7–14 have gain stages."*
- **Effort:** 10 min.

### 3.6 Trim fader direction is ambiguous
- **Observed:** dragging the Return‑3 fader **up** raised the value to 20, and per the guide trim is `0 = unity … 33 = mute`. So up = *more* attenuation = quieter, which is the opposite of every mixer fader a guitarist has touched (up = louder).
- **Fix:** either invert the fader so up = louder (0 at top), or label the scale clearly ("0 unity → 33 mute") with min/max captions. Decide deliberately; don't leave it implicit.
- **Effort:** 30 min.

---

## 4. Commercial‑viability roadmap (beyond bug‑fixing)

These are the things that separate "a hack that works for me" from "a product other Liquid Router owners will trust." Ordered by leverage.

### 4.1 Cross‑platform — you're macOS‑only today
The entire premise ("native on Apple Silicon, no kext") is a **macOS** story. But the dead‑hardware install base is overwhelmingly **Windows** (FAMC's original editor was Windows). The protocol is OS‑agnostic — it's plain FTDI serial at 230400. To go commercial:
- **Windows:** the FTDI VCP driver already exposes a COM port; the EEPROM PID trick works via `pyftdi`/`libusb` (Zadig may be needed to bind WinUSB for the EEPROM rewrite, then revert to VCP). Port the `/dev/cu.usbserial-*` discovery to enumerate `COM*`.
- **Linux:** `ftdi_sio` exposes `/dev/ttyUSB*`. Mostly free.
- **Action:** abstract port discovery behind one function with per‑OS branches; test the EEPROM step on Windows. This roughly **10×'s your addressable users.**

### 4.2 Distribution — don't make musicians use a terminal
`python3 -m venv … && pip install … && python app.py` is a non‑starter for the average guitarist buying a used Router. Options, cheapest first:
- **PyInstaller one‑file app** that bundles Flask + the vendored client and auto‑opens the browser. Ship a signed `.app` (mac) and `.exe` (win). This alone makes it sellable.
- Longer term: a Web Serial single‑page app (see 4.4) removes the install entirely.

### 4.3 The EEPROM PID rewrite is a scary first‑run step
Rewriting a device's USB EEPROM is **irreversible if it goes wrong** and terrifying to a non‑technical buyer. For commercial use:
- Wrap it in a guided, idempotent tool that (a) auto‑backs‑up the EEPROM to a timestamped file, (b) verifies the backup readback before writing, (c) shows a clear "revert" button, (d) refuses to run twice.
- Document the failure modes and recovery explicitly.
- Consider whether you can avoid the rewrite on Windows (FAMC's PID + a provided `.inf` may let the in‑box FTDI driver bind without changing the chip).

### 4.4 Consider Web Serial to delete the backend entirely
Chrome ships the Web Serial API; the device is plain FTDI serial. A single static HTML file could talk to the port directly — **zero install, no Python, no port conflict, no localhost server, and the entire P0 security section evaporates** (there's no server to attack). Trade‑offs: Chrome/Edge only (no Safari/Firefox Web Serial), and you'd reimplement the protocol in JS. Given you've *already proven the protocol*, this is the most defensible long‑term architecture for a consumer product. At minimum, decide consciously: right now you pay the full cost of a backend for an app you told me to open in Chrome.

### 4.5 Licensing, liability, and the dead‑vendor angle
- FAMC is defunct, but their firmware, the DIN reference dump (`lr_din_phase1.syx`), and any captured editor traffic may carry IP you don't want to ship in a paid product. Get clear on what's *your* RE work (fine to sell) vs. *their* artifacts (don't redistribute).
- Add a `LICENSE`, a clear **"use at your own risk, may brick your device"** disclaimer, and an EEPROM‑backup warranty‑style notice. For a tool that rewrites hardware EEPROM and overwrites presets, this is not optional.
- The `FORUM_POST.md` community route is smart for adoption — a free read‑only version + paid write/Sync features is a plausible model.

### 4.6 Test coverage for the protocol layer
The decoders/encoders (`decode_routing`, `nibble_enc/dec`, `encode_loop_group`, `splice_preset`, the gain 0xB9 hi‑lo fix, amp bitmaps) are pure functions over bytes — **ideal for unit tests.** Commit the matched `lr_v6_*/lr_din_*` pairs as fixtures and assert round‑trip equality. This protects against regressions when you refactor for cross‑platform, and is the kind of thing a buyer/collaborator will look for.

---

## 5. UAT Plan

### 5.1 Approach
Black/grey‑box UAT against the running editor. Tests are grouped by risk. **Hardware‑writing tests (Send to LR, Sync All, wiring ties, send_raw) are marked ⚠ WRITE and must be run only on scratch presets (#250 is the documented clean scratch) with a fresh `.syx` backup taken first.** Everything else is read/stage/revert only and is safe against live data.

### 5.2 Environment / preconditions
- Editor launched (`python app.py`), browser on `http://localhost:5005/`.
- Router on its normal preset screen, USB‑B connected, PID at 0x6015.
- A `.syx` backup saved **before** any ⚠ WRITE test.

### 5.3 Test matrix

| # | Area | Steps | Expected | Type | Result (this pass) |
|---|------|-------|----------|------|--------------------|
| T01 | App load | Open `:5005` | UI renders, preset list = 256, no console errors | read | ✅ Pass |
| T02 | Connect | Click Connect | Badge → CONNECTED, log shows N presets from port, LED green | read | ⚠ Not run live (device was NOT CONNECTED in session) |
| T03 | Status truth | Compare header badge vs log after load | They agree | read | ❌ **Fail** — badge "NOT CONNECTED" while log says 256 presets loaded (§2.3) |
| T04 | Preset nav | Click rows 1, 10, 137, 256 | Each loads into all panels; LCD + rail highlight track | read | ✅ Pass (no jump‑to; manual scroll for 137) |
| T05 | Preset search | Find a search box | Type‑to‑filter exists | read | ❌ **Fail** — no search input (§3.3) |
| T06 | Device panel | Open Device | Front‑panel mirror + colour key render | read | ✅ Pass — good |
| T07 | Trim edit | Drag Return‑3 fader | Value updates, dirty ● appears | stage | ✅ Pass (value=20; direction ambiguous, §3.6) |
| T08 | Revert | Click Revert on a staged preset | Confirm dialog, value restored, dirty ● cleared | stage | ⚠ Partial — works, but native `confirm()` froze the tab (§2.1); on #010 the ● did **not** clear (§2.2) |
| T09 | Dirty flag truth | Load a never‑edited preset (#001) | No dirty ● | read | ❌ **Fail** — #001 shows ● on fresh load (§2.2) |
| T10 | Gain panel | Open Gain, drag a fader | Sends 7–14 only, value 0–127 | stage | ✅ Pass (no capability legend, §3.5) |
| T11 | Routes drag | On scratch #010, drag IN→OUT | Cable drawn, counters increment, "Unsaved" appears | stage | ✅ Pass |
| T12 | Routes revert | Revert the test route | Cable removed, counters → 0 | stage | ✅ Pass (after auto‑accepting the frozen confirm) |
| T13 | Routes Copy/Paste | Copy a preset's routing, Paste into another | Matrix copies | stage | ⏳ Not exercised this pass |
| T14 | Loops panel | Open Loops, toggle Live⇄Capture | Table reflects source; no write on toggle | read | ✅ Pass (toggle present; live read not verified — not connected) |
| T15 | Settings nav | Toolbar Settings vs sidebar Settings | Same/!ambiguous label resolves predictably | read | ⚠ Note — "Settings" resolves to two different pages under one icon (§ IA) |
| T16 | Names save | Edit a Global Name, Save Names | Persists | stage | ⏳ Not exercised |
| T17 | Keyboard | Press ↑/↓, ⌘S, `/` | Shortcuts act | read | ❌ **Fail** — no key handler (§3.4) |
| T18 | Offline CDN | Block network, reload | Editor still fully works | read | ❌ **Fail (by inspection)** — Socket.IO from cdnjs (§2.4) |
| T19 | CORS guard | From another origin, `fetch('/api/log')` | Blocked | security | ❌ **Fail** — `cors_allowed_origins='*'`, no origin guard (§1.2) |
| T20 | Network bind | `curl http://<lan-ip>:5005/` from another machine | Refused | security | ❌ **Fail (by inspection)** — binds `0.0.0.0` (§1.1) |
| T21 ⚠ WRITE | Send to LR | On #250, stage a name change, Send | Device ACKs `f0 09 f7`, only name bytes change, read‑back matches | write | ⏳ **Run only with backup** — not run this pass |
| T22 ⚠ WRITE | Surgical write | On #250, change ch3 trim only, Send, re‑read | Exactly one field changed | write | ⏳ Deferred |
| T23 ⚠ WRITE | Sync All caveat | With a *drifted* preset, Sync All | All records revert to reference; destructive warning shown first | write | ⏳ Deferred — confirm a real warning gates it |
| T24 ⚠ WRITE | Wiring tie | Change one tie dropdown | Transmits immediately (per design); reflected in cmd 0x0B | write | ⏳ Deferred — verify the "immediate" behaviour is signalled (§3.2) |
| T25 ⚠ WRITE | Reset Preset | Reset #250, review, Send, re‑read | Factory defaults land | write | ⏳ Deferred |
| T26 | Recovery | Connect returns 0 bytes → press [sel] → retry | Reconnects | read | ⏳ Needs device |

### 5.4 UAT exit criteria (recommendation)
- **Block release** on every ❌ in T03, T09, T19, T20 (the trust + security failures).
- **Should‑fix** before wider sharing: T05, T17, T18, T08/T2.1.
- ⚠ WRITE tests T21–T25 must all pass on scratch #250 with read‑back verification, with a `.syx` backup taken first, before any "write is safe" claim in marketing.

---

## 6. Suggested execution order

1. **P0 security bundle** (§1.1–1.3) — `app_patches/01`, `02`. *Do this first; it's the only set that's actually dangerous.*
2. **Vendor Socket.IO** (§2.4) — `app_patches/06`. *Cheap, removes the offline failure.*
3. **Replace native dialogs** (§2.1) — `app_patches/03`. *Unblocks reliable Sync All.*
4. **Status badge truth** (§2.3) + **dirty flag** (§2.2) — `app_patches/04`, `05`. *Restores trust in the two key indicators.*
5. **UX batch** (§3.1–3.6) — `app_patches/07`–`10` + legends. *One afternoon, big perceived‑quality jump.*
6. **Commercial roadmap** (§4) — scope separately; Web Serial (4.4) vs PyInstaller (4.2) is the fork‑in‑the‑road decision to make before investing further.

---

*Patches are written against the exact lines confirmed in `app.py` (CORS @747, run/bind @2895, CDN tag in the inline template). Re‑check line numbers if the file has moved since 2026‑06‑10.*
