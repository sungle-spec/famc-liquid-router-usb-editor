# FAMC Liquid Router A-16 — USB Editor User Guide

Everything you need to actually use the editor. Starts from zero — no sysex or USB
knowledge assumed. This is the **USB-direct** editor: it talks to the Router over a
single USB-B cable on Apple Silicon macOS, no MIDI interface and no DIN cabling.

![The editor: toolbar, LCD, preset rail and Settings panel](docs/img/overview.png)

- [1. Concepts — what the Liquid Router actually is](#1-concepts)
  - [Sends and Returns](#sends-and-returns)
  - [Loops — the most confusing term](#loops--the-most-confusing-term)
  - [The four preset modes](#the-four-preset-modes)
  - [Loop Groups and Slots](#loop-groups-and-slots)
  - [Init state, Spill, and bypass](#init-state-spill-and-bypass)
- [2. First-time setup (USB)](#2-first-time-setup-usb)
- [3. Editor UI tour](#3-editor-ui-tour)
- [4. Worked examples (Loop Switch mode)](#4-worked-examples-loop-switch-mode)
  - [Example A: Simple 3-pedal guitar chain](#example-a-simple-3-pedal-guitar-chain)
  - [Example B: Delay with tails (Spill)](#example-b-delay-with-tails-spill)
  - [Example C: Stereo rig, two amps](#example-c-stereo-rig-two-amps)
  - [Example D: Two presets, different effect order](#example-d-two-presets-different-effect-order)
- [5. The big one: a 14-pedal, MIDI-switchable rig](#5-the-big-one-a-14-pedal-midi-switchable-rig)
- [6. Worked examples (Mix/Route mode)](#6-worked-examples-mixroute-mode)
  - [Example E: Parallel split to two amps](#example-e-parallel-split-to-two-amps)
  - [Example F: MIDI-controlled expression pedal volume](#example-f-midi-controlled-expression-pedal-volume)
- [7. Amp switching, trim, gain](#7-amp-switching-trim-gain)
- [8. Loop definitions (Define Loops panel)](#8-loop-definitions-define-loops-panel)
- [9. Global settings](#9-global-settings)
- [10. Backup, restore, reset, safety](#10-backup-restore-reset-safety)
- [11. Troubleshooting](#11-troubleshooting)
- [Appendix: What the original FAMC manual skips over](#appendix-what-the-original-famc-manual-skips-over)
- [Appendix: MIDI Implementation](#appendix-midi-implementation)

> All screenshots in this guide are generated straight from the editor with
> `python scripts/gen_screenshots.py` — if the UI changes, re-run it and the
> pictures stay honest.

---

## 1. Concepts

The Liquid Router A-16 is an analog audio switching matrix controlled by a digital brain.
Think of it as 16 audio inputs (**Returns**) that can be routed to 16 audio outputs
(**Sends**) in any combination, with the routing stored in 256 presets that you recall by
MIDI or front-panel buttons.

Every "smart" feature on the device is built on top of that basic switching idea.

### Sends and Returns

This is the one bit of terminology to get right. Everything else flows from it.

| Term | What it means on the router | What that means in practice |
|---|---|---|
| **Return** (input to router) | A 1/4" jack on the back labelled **INPUT** 1–16, plus the front-panel jack for channel 1 | Comes **into** the router from your guitar, an effect's output, a line-out, etc. |
| **Send** (output from router) | A 1/4" jack on the back labelled **OUTPUT** 1–16 | Goes **out** of the router to an effect's input, an amp input, etc. |

The names follow the perspective of a traditional amp effects loop. When your amp "sends"
signal to an effect, that's our **Send**. When the effect "returns" signal to the amp,
that's our **Return**.

Rules of thumb:
- Anything that produces signal (guitar, effect output, line-out) plugs into a **Return** (INPUT).
- Anything that accepts signal (effect input, amp input) plugs into a **Send** (OUTPUT).
- On each channel number the Return and Send are independent jacks. Channel 7's Return and
  channel 7's Send are not connected to each other internally — the router decides what
  connects to what based on the active preset.

### Loops — the most confusing term

In the Liquid Router world, a **Loop** is **one external device** — a single fuzz pedal, a
single delay, a single amp — and its two sides are:
- The **Send** channel that goes **to** the device's input
- The **Return** channel that comes **from** the device's output

A typical pedal loop uses the *same channel number* for Send and Return:
```
Router Send 5  →  Fuzz Pedal IN
Router Send 5  →                Fuzz Pedal OUT  →  Router Return 5
```
The router's firmware enforces that pedal loops use matching Send/Return channels (see
[Loop definitions](#8-loop-definitions-define-loops-panel)). If you change the Send channel
in a loop definition, the Return changes to match.

A few exceptions:
- A **guitar input** is Return-only (it has no Send side — the guitar is the signal source).
- An **amp input** is Send-only (it has no Return side — the amp is the signal destination).
- These "one-sided" endpoints still occupy a loop slot, but only half the loop.

### The four preset modes

Each preset picks one of four operating modes. This is the single biggest decision you make
per preset, and it changes what the front-panel buttons do.

| Mode | What the preset does | When to use it |
|---|---|---|
| **Loop / Switcher** | The router auto-wires a signal chain based on a list of loops you put in order, and the 16 front-panel buttons turn individual loops on/off at performance time. | Normal live-playing mode. 90% of presets. |
| **Mix / Route** | You manually wire every Return-to-Send connection in a free-form 16×16 matrix. The front-panel buttons show which channels are active. | Parallel routing, splits, "effects as mixer inputs", unusual signal flow. |
| **Fade Mute** | Preset fades all trim-controlled channels to mute over ~100 ms. | Between-song silence; dedicate a preset to "quiet." |
| **Hard Mute** | Preset instantly mutes all trim-controlled channels. | Emergency mute. |

**Loop Switch vs Mix/Route in one sentence:** Loop Switch is "give me a pedalboard I can
stomp on." Mix/Route is "let me wire it myself like a studio patch bay."

### Loop Groups and Slots

When a preset is in Loop / Switcher mode, it uses **Loop Groups** to describe the signal
chain. A preset has two groups (Group 1 and Group 2), and each group is an ordered list of
up to **16 slots**. Each slot holds either nothing or a reference to one of the 30 **Loop
Definitions**.

```
Group 1 (one signal chain):
  Slot 1: Guitar In
  Slot 2: Fuzz (Loop #05)
  Slot 3: Delay (Loop #07)
  Slot 4: Amp 1 (Loop #15)
  Slots 5–16: empty

Group 2 (optional second chain, independent):
  Slot 1: empty  → group 2 not used in this preset
```

Why two groups? Three common reasons:
- **Stereo rigs.** Left chain in Group 1, right chain in Group 2.
- **Multiple amps.** Amp 1 chain in Group 1, Amp 2 chain in Group 2.
- **Advanced routing.** A single loop can appear in *both* groups to tee signal.

Each group processes slots in order: slot 1's output feeds slot 2's input, slot 2's output
feeds slot 3, and so on. When you turn off a loop, the router rewires to skip it — slot 1
now feeds slot 3 directly, no clicks, no audio glitches.

### Init state, Spill, and bypass

When a preset loads, each slot has an **initial state**:
- **Init ON** — loop is active on preset load (bright green button on the device)
- **Init OFF** — loop is bypassed on preset load (dim green button on the device)

During the song, you toggle loops on/off with the device's front-panel buttons (or MIDI —
see the [MIDI appendix](#appendix-midi-implementation)). Switching presets resets all loops
to their init state.

**Spill** is a property of the *loop definition* (not the slot). If Spill = YES for a loop,
when you bypass that loop its *output keeps flowing* even though no new signal is going in.
This is what you want for delays and reverbs so the tails ring out; you want it OFF for
straight effects like distortion where bypassed should mean silent.

**Slot 1 firmware quirk.** The first assigned slot of each group is treated by the device
firmware as an "input source" and always loads bypassed (dim) regardless of its init
setting. Press its button once on the device to activate it, or put your signal source
(guitar) at Slot 1 and don't worry about bypassing it.

---

## 2. First-time setup (USB)

Unlike the original DIN/MIDI editor, this one needs no MIDI interface — just the USB-B cable
that came with the Router. There's a **one-time** preparation step so macOS sees the Router
as a serial port.

### Step 1 — one-time EEPROM PID change (macOS)

FAMC's Mac driver was an FTDI kernel extension that won't load on Apple Silicon. Instead we
rewrite the Router's FTDI chip USB Product ID from FAMC's custom value to the standard FT-X
value `0x6015`, so **Apple's own built-in driver** exposes it as a serial port. It's
reversible and the EEPROM is backed up.

Use the **guided wizard** — it auto-backs-up the EEPROM, verifies every step, and is a
dry-run unless you pass `--write`:

```bash
brew install libusb
.venv/bin/pip install pyftdi pyusb
python scripts/eeprom_setup.py status            # show the current PID
python scripts/eeprom_setup.py setup --write     # back up + verify, then write 0x6015
```

Unplug/replug the USB-B cable → the Router appears as `/dev/cu.usbserial-XXXXXXXX`
(the suffix is your unit's FTDI serial number). You only ever do this once. To undo it,
`python scripts/eeprom_setup.py revert --from scripts/ARTIFACTS/<your-backup>.bin --write`.
The raw `pyftdi` route and the full background live in
**[USB_DIRECT_MAC.md](USB_DIRECT_MAC.md)**.

### Step 2 — launch the editor

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # serves on http://localhost:5005 (and opens your browser)
```
It opens **http://localhost:5005** automatically (`./run.sh` does the same in one command —
see **[GETTING_STARTED.md](GETTING_STARTED.md)**). On launch the editor loads the bundled
reference dump so you can browse and edit offline; **Connect** replaces that view with the
live device. The editor is **localhost-only** (it can write to your hardware, so it
deliberately isn't reachable from the rest of the network) and works fully **offline** —
no internet needed next to the rack.

### Step 3 — connect

Make sure the Router is on its **normal preset screen** (not in a menu), then click
**🔌 Connect** in the toolbar (or **⚡ Connect** in Settings → USB Direct Connection). The
device switches to "Editor Mode", the LED beside the preset display turns green, and the
editor fills with your live presets, loop definitions and wiring ties — read straight off the
device. No file to load, no dump to trigger.

> If a connect returns nothing, press **[sel]** on the device to return to its normal preset
> screen and click Connect again.

Now you have a working baseline. Edit anything and click **⬆ Send to LR** to write it back —
the device acknowledges every write.

### Other platforms

The editor runs anywhere Python does. Per-OS first-run notes:

- **macOS** — needs the one-time EEPROM PID change above (Step 1) so Apple's built-in
  driver exposes the serial port.
- **Linux** — the kernel's `ftdi_sio` driver exposes the Router as `/dev/ttyUSB0`. Give
  your user serial permission once: `sudo usermod -a -G dialout $USER`, then log out and
  back in. If the device is still at FAMC's custom PID, either do the EEPROM step (Step 1)
  or teach the driver the ID: `echo 0403 87c1 | sudo tee
  /sys/bus/usb-serial/drivers/ftdi_sio/new_id`.
- **Windows** — **install the FAMC drivers first** (they're packaged with the original
  FAMC editor download): they bind the Router's USB ID as a COM port, and this editor
  then finds it by the FTDI vendor ID — no EEPROM change needed. If your Router already
  had the macOS EEPROM step done, Windows' standard FTDI VCP driver picks it up instead;
  either state works. (Windows/Linux have not yet been verified against a live Router —
  macOS has; please report results.)

---

## 3. Editor UI tour

### The toolbar (top row of glossy buttons)

![Toolbar](docs/img/toolbar.png)

Left to right:

- **📂 Open / 💾 Save** — load/save the editor's in-memory state as a JSON file (a snapshot of
  your edits, not a device dump).
- **✕ Clear Settings** — clear the current preset's routing connections.
- **⟲ Reset Preset** — stage the current preset back to factory defaults (name `Preset #NNN`,
  Loop mode, no routes, trims 0, gains 127, no amp overrides, empty loop groups). It only
  *stages* the reset — review it, then **Send to LR** to write it.
- **▣ Presets** — jump to Settings, scroll to Preset Identity.
- **⟲ Define Loops** — jump to the Loops panel.
- **⚙ Settings** — jump to the Settings panel.
- **⬆ Send to LR** — write the current preset (name / mode / loops / routing / trims / gains /
  amps) to the device. Surgical: only the fields you changed are sent.
- **⇈ Push Config** — write *every staged (●) preset* to the device, still surgically. This is
  the offline-edit path (see [Section 10](#10-backup-restore-reset-safety)).
- **🔄 Restore .syx** — write a **loaded `.syx` backup** over every record on the device
  (destructive — see [Section 10](#10-backup-restore-reset-safety)). Greyed out until you
  load a backup, because Connect alone loads the bundled write-base, not your device's state.
- **🔌 Connect** — connect/re-read the device over USB.

Colour language: **green buttons talk to the device constructively** (Connect, Send, Push
Config), **red buttons destroy or overwrite something** (Clear, Reset, Restore .syx) — pause
before clicking red.

### The LCD preset display

![LCD display strip](docs/img/lcd.png)

A two-line green LCD showing the selected preset's number, full name and nick name — styled
like the device's own screen. To its right: the **connection LED and status** (red "NOT
CONNECTED" / green "CONNECTED" — this is server-truth, never a guess), how many presets are
loaded and from which source (`live` device or `reference`), and the current preset's Mode.

### Preset rail (left, vertical)

<img src="docs/img/preset-rail.png" width="360" align="right">

A scrolling list of all 256 presets with a sticky **PRESETS (256)** header and a **filter
box**. Click any row to load that preset into every panel. The active preset is highlighted
green and the list auto-scrolls to keep it in view.

- **Filter** — type a number, full name or nick to narrow the list. Enter on a number jumps
  straight to that preset; Esc clears the filter:

  <img src="docs/img/preset-rail-filter.png" width="360">

- **Yellow ● dot** — that preset has edits that differ from the device. The dot appears only
  on a real change and clears when you Revert, Send, or edit back to the original value.

<br clear="right">

### Keyboard shortcuts

- **↑ / ↓** (or `[` / `]`) — previous / next preset
- **/** — focus the preset filter box
- **⌘/Ctrl + S** — save editor state to JSON
- **⌘/Ctrl + Enter** — Send the current preset (with a confirm)

Shortcuts are ignored while you're typing in a field.

### Sidebar (icons, far left)

Switches between panels:

- **Device** — skeumorphic render of the LR A-16's front panel with live button-state
  mirroring, plus a colour-key legend explaining every state. Useful for seeing what a preset
  will look like on the real device before sending. (Pictured in
  [Example A](#example-a-simple-3-pedal-guitar-chain).)
- **Settings** — preset identity, mode, amp overrides, wiring ties, global device settings,
  loop group 1/2 sequences, USB connection, backup/restore, names.
- **Trim** — 16-channel vertical fader bank for Return trim (ch 3–16 active).
- **Gain** — 8-channel vertical fader bank for Send gain (ch 7–14).
- **Routes** — drag-and-drop patch bay (used in Mix/Route presets).
- **Loops** — 30-row table of loop definitions, with the Live ⇄ Capture-time source toggle.
- **Log** — timestamped activity and errors.

### The Settings panel cards

**Preset Identity** — the preset's number, 14-character full name and 8-character nick
(what the device's little per-button LCDs show):

<img src="docs/img/card-identity.png" width="720">

**Preset Mode + AMP Switch Overrides** — the mode dropdown and the four amp relay
overrides (see [Section 7](#7-amp-switching-trim-gain)):

<img src="docs/img/card-mode-amps.png" width="720">

The Wiring Ties and Global Device Settings cards are global (not per-preset) — see
[Section 9](#9-global-settings). The Group 1/2 Loop Sequence tables are how you build
chains — the worked examples below use them constantly.

### The Log panel

![Log panel](docs/img/log-panel.png)

Every action the editor takes — loads, sends, ACKs from the device, errors — with
timestamps. If something behaves oddly, look here first; it's the same story the server
sees.

---

## 4. Worked examples (Loop Switch mode)

These walk through real setups. All assume you've clicked **Connect** and are ready to edit.

### Example A: Simple 3-pedal guitar chain

**Goal:** Guitar → Fuzz → Delay → Amp, each pedal individually stompable.

**Physical wiring:**
- Guitar cable plugs into the router **front-panel** jack (this is Return 1's front input).
- Fuzz: Send 5 → Fuzz IN. Fuzz OUT → Return 5. (Uses loop channel 5.)
- Delay: Send 7 → Delay IN. Delay OUT → Return 7. (Uses loop channel 7.)
- Router Send 15 → Amp input. (Amp is Send-only, no return needed. Uses channel 15.)

**Step 1 — define the loops** (Loops panel — only needs doing once per rig, not per preset).
Click **⟲ Define Loops** in the toolbar and fill in a row per device:

![Loop definitions for Example A](docs/img/loops-example-a.png)

| # | Full Name | Channel | Spill |
|---|---|---|---|
| 01 | GTR In | 1 | NO |
| 05 | Fuzz | 5 | NO |
| 07 | Delay | 7 | YES (we want tails) |
| 15 | Amp 1 | 15 | NO |

Each row's **Channel** is the Send-N / Return-N pair used by that external device. Click the
**SEND** button on each row you edit — loop definitions write to the device immediately,
independent of the preset's Send to LR.

**Step 2 — build the preset** (Settings → Group 1 Loop Sequence). Pick each slot's loop
from the dropdown and set its init state:

<img src="docs/img/groups-example-a.png" width="720">

| Slot | Loop Assignment | Init State |
|---|---|---|
| 1 | 01 \| GTR In | ON |
| 2 | 05 \| Fuzz | OFF (keep fuzz off by default) |
| 3 | 07 \| Delay | OFF |
| 4 | 15 \| Amp 1 | ON |
| 5–16 | DISABLE | — |

Set **Mode** to `Loop / Switcher` and give the preset a name like `CLEAN` in Preset
Identity.

**Step 3 — preview and send.** Open the **Device** panel to see exactly what the preset
will look like on the real hardware — bright green = active loop, dim green = bypassed:

![Device panel preview of Example A](docs/img/device-example-a.png)

Buttons 1 and 4 (GTR In, Amp 1) light bright; 2 and 3 (Fuzz, Delay) sit dim, ready to
stomp. Happy? Click **⬆ Send to LR**.

**Result:** On the device, pressing buttons 1–4 toggles each loop. Button 1 (GTR In) always
loads dim — press it once to activate (the slot-1 quirk). The chain is Guitar → Fuzz (off by
default) → Delay (off) → Amp, but all four buttons let you bring effects in and out live.

### Example B: Delay with tails (Spill)

**Goal:** Same as Example A, but when you turn the delay off mid-song, the echoes should keep
ringing out instead of cutting dead.

Only change: on the Loops panel, set **Loop 07 (Delay) Spill = YES** and hit its SEND button.
(You can also flip Spill straight from the Group table's Spill column — it edits the same
loop definition.)

Now when you bypass the Delay slot during play:
- Without Spill: instantly silent delay tail. Abrupt.
- With Spill: the delay's output continues feeding into the next slot (Amp 1) as its feedback
  decays. Musically seamless.

Spill does not affect the dry signal — the guitar→amp path still bypasses the delay. It only
keeps the delay *output* flowing so the decay finishes.

### Example C: Stereo rig, two amps

**Goal:** Stereo chorus → Amp L and Amp R.

**Physical wiring:**
- Guitar → front panel (Return 1 as before).
- Chorus IN ← Send 9. Chorus Left OUT → Return 9. Chorus Right OUT → Return 10.
- Amp L ← Send 13. Amp R ← Send 14.

**Loop definitions:**

| # | Full Name | Channel | Spill |
|---|---|---|---|
| 01 | GTR In | 1 | NO |
| 09 | Chorus L | 9 | YES |
| 10 | Chorus R | 10 | YES |
| 13 | Amp L | 13 | NO |
| 14 | Amp R | 14 | NO |

**Group 1** (left channel chain):
```
Slot 1: GTR In
Slot 2: Chorus L
Slot 3: Amp L
```

**Group 2** (right channel chain):
```
Slot 1: GTR In    ← same guitar feeds both groups
Slot 2: Chorus R
Slot 3: Amp R
```

Mode = Loop / Switcher. Groups 1 and 2 run independently. Stereo chorus splits the signal
into its two outputs; each group carries one side to its amp. On the Device panel, Group 2's
loops show **red** instead of green — that's how the hardware distinguishes them too.

> ⚠️ When a single Return feeds multiple Sends (GTR In → two groups), the analog signal is
> attenuated. Compensate by raising the **Gain** on Sends 13 and 14 (ch 7–14 have gain pots).
> See [Section 7](#7-amp-switching-trim-gain).

### Example D: Two presets, different effect order

**Goal:** Preset `CLEAN` has Fuzz → Delay → Amp. Preset `LEAD` has Delay → Fuzz → Amp (fuzz
*after* delay for a different texture).

**You don't change the loop definitions — only the order in each preset's Group 1.**

`CLEAN` Group 1:
```
1: GTR In
2: Fuzz  (Loop 05)
3: Delay (Loop 07)
4: Amp 1 (Loop 15)
```

`LEAD` Group 1:
```
1: GTR In
2: Delay (Loop 07)   ← swapped
3: Fuzz  (Loop 05)   ← swapped
4: Amp 1 (Loop 15)
```

Same Loop Definitions, same physical wiring, different slot order. The router rewires the
patch bay when you change presets.

---

## 5. The big one: a 14-pedal, MIDI-switchable rig

This is the full-monty rig the router was built for: guitar in, **every channel used**,
every pedal switchable from a MIDI foot controller. (The condensed reference version lives
in [docs/RIG_SETUP.md](docs/RIG_SETUP.md).)

**The plan:**
- Guitar → front-panel CHAN 1 INPUT (= Return 1)
- Channels 2–15 → fourteen individual pedals (Send k → pedal IN, pedal OUT → Return k)
- Send 16 → the output (amp / next stage)
- Every loop switchable by MIDI CC — no per-loop configuration needed, it's built into the
  firmware.

Hardware placement tips (from the official manual): channels **1, 2 and 7 are the Hi-Z
inputs** — put your most impedance-sensitive pedal (fuzz, vintage wah) on channel 2 or 7.
Trim exists on channels 3–16, gain on sends 7–14, and sends 7–14 are the balanced outputs.

**Step 1 — define all 16 loops** (once per rig). Loop number = channel number keeps your
head straight:

![All 16 loop definitions for the 14-pedal rig](docs/img/rig14-loops.png)

Loop 01 `GTR In` (ch 1, return-only), loops 02–15 one per pedal (Spill = YES on
time-based effects — chorus, flanger, delay, reverb), loop 16 `Output` (ch 16, send-only).
Click SEND on each row.

**Step 2 — build the preset.** Mode = `Loop / Switcher`, and Group 1 uses **all 16
slots** — signal flows top to bottom, so this *is* your pedalboard order:

<img src="docs/img/rig14-group1.png" width="720">

Slot 1 = GTR In (init ON), slots 2–15 = the pedals in chain order (init to taste — the
screenshot shows an "everything bypassed" clean preset), slot 16 = Output (init ON).

**Step 3 — check the Device panel.** Bright green for GTR In and Output, dim green for all
fourteen bypassed pedals, exactly what the hardware will show:

![Device panel for the 14-pedal rig](docs/img/rig14-device.png)

Send the preset. Duplicate it (select another preset, build a different combination of init
states) for each song section — a preset per sound, all sharing the same 16 loop
definitions.

**Step 4 — MIDI-switch everything.** Nothing to configure: the firmware maps **defined
loop N to CC#(70+N)** (value 127 = ON, 0 = OFF) on the router's MIDI channel:

| Loop | What | CC# |
|---|---|---|
| 01 | GTR In | CC#71 |
| 02–15 | your pedals | **CC#72 … CC#85** |
| 16 | Output | CC#86 |

Program your foot controller's buttons to those CCs, make sure it transmits on the router's
**MIDI channel** (Settings → [Global Device Settings](#9-global-settings) — or the front
panel), and use PC# 0–127 to jump between presets. The complete command chart is in the
[MIDI appendix](#appendix-midi-implementation).

> The slot-1 quirk applies here too: after a preset change, GTR In loads bypassed. Send
> CC#71 value 127 from the foot controller as part of your preset-change macro (most FAMC
> LF+ and similar controllers can chain a PC + CC), or tap button 1 once.

---

## 6. Worked examples (Mix/Route mode)

Use Mix/Route when you need routing that isn't a single chain. Groups and loop ordering are
ignored — what you see in the Routes panel patch bay is exactly what the router does.

### Example E: Parallel split to two amps

**Goal:** Guitar into a pitch-shifter and a delay, both running in parallel, pitch goes to
Amp 1, delay's two outputs go to Amps 1 and 2.

Set the preset's **Mode** to `Mix / Route`, open the **Routes panel**, and drag cables from
Returns (left) to Sends (right):

![Routes panel with a parallel split](docs/img/routes-example-e.png)

```
Return 1 (guitar)    →  Send 5 (Pitch IN)
Return 1 (guitar)    →  Send 4 (Delay IN L)      ← splits signal
Return 5 (Pitch OUT) →  Send 14 (Amp 1)
Return 4 (Delay OUT L) → Send 14 (Amp 1)         ← pitch and delay both into Amp 1
Return 8 (Delay OUT R) → Send 13 (Amp 2)
```

Each Return's cable count shows on its pill (GTR IN ×2 = split two ways); click a cable to
remove it; the footer tracks totals. **Send to LR** when it matches your head. This kind of
web isn't describable with loop groups — it's a matrix, so use Mix/Route.

### Example F: MIDI-controlled expression pedal volume

**Goal:** Make Send 7 (a level insert) respond to MIDI Control Change #107, so an expression
pedal can ride its volume.

1. In Routes, create a 1:1 route for channel 7: drag Return 7 → Send 7.
2. In Settings, ensure the preset is in **Mix / Route** mode. Send to LR.
3. From a MIDI controller plugged into the **Router's own 5-pin DIN MIDI IN**, send CC#107
   with values 0–127. Channel 7's output level tracks the CC value.

The mapping of CC# → channel is fixed: **CC#107** controls channel 7's output level, CC#108
controls channel 8, …, up to CC#114 for channel 14. Only channels 7–14 have gain control
hardware.

> Note: live CC/PC control is a **device** feature over its DIN MIDI port and is independent
> of this editor — the USB editor's job is to set up the route and mode. The DIN MIDI ports
> keep working normally even though the editor uses USB.

---

## 7. Amp switching, trim, gain

**AMP Switch Overrides** (Settings → Preset Mode card, pictured in
[Section 3](#3-editor-ui-tour)). The router has 4 isolated amp-channel switch outputs on
the back. Each preset can set each switch to:
- **NONE** (don't care — whatever the amp is doing stays)
- **FORCE 1** (close the channel switch — typically selects the amp's dirty channel)
- **FORCE 2** (open the switch — typically selects clean channel)

Exact behavior depends on your amp's foot-switch wiring (see your amp's manual). The router
just closes or opens a relay.

**Trim** (Trim panel). 16 vertical faders controlling Return (input) attenuation. Range
**0** (unity, no change) to **33** (mute). Applies after the Return jack, before the router
matrix. Use it to level-match pedals whose outputs differ in volume:

![Trim panel](docs/img/trim-panel.png)

Channels 1–2 don't have trim hardware; their faders are disabled (greyed out above). A
fader dragged to 33 shows **MUTE**.

**Gain** (Gain panel). 8 vertical faders for Sends **7–14** only (the channels with actual
gain stages). The device stores **0–127** (default 127). Pre-amp-like boost for a channel's
output — useful for making up level loss when a Return feeds several Sends in parallel:

![Gain panel](docs/img/gain-panel.png)

---

## 8. Loop definitions (Define Loops panel)

30 entries, one per physical pedal or amp in your rig. Edit once per rig, reused across all
256 presets. (Pictured in [Example A](#example-a-simple-3-pedal-guitar-chain) and
[the 14-pedal rig](#5-the-big-one-a-14-pedal-midi-switchable-rig).)

| Column | What |
|---|---|
| **#** | Loop number (1–30). Reference this in Group 1/2 slot dropdowns. |
| **Full Name** | 14-char descriptive name. Shows everywhere (device LCD, editor dropdowns). |
| **Nick** | 8-char short name. Shows on device LCDs with limited space. |
| **Channel** | 1–16. The Send/Return pair the device uses. Firmware links Send and Return to the same number — changing one changes the other. |
| **Spill** | YES/NO. See [Init state, Spill, and bypass](#init-state-spill-and-bypass). |
| **SEND** | Transmits that single loop record to the device. |

Click SEND after editing each row. Edits take effect immediately on the device and are
reflected on the physical LEDs next time you load a preset using that loop.

### Live vs Capture-time source

At the top of the Loops panel is a **Source** toggle (visible in the
[rig screenshot](docs/img/rig14-loops.png)):

- **● Live device** — the loop definitions (and the global wiring ties) shown are read live
  off the connected Router. This is the default after Connect.
- **○ Capture-time** — shows the values from the bundled reference dump captured when this
  editor was built, instead of the live device.

Use it to compare your current device against the known-good reference. The toggle is
display-only — it doesn't write anything — and it covers both the loop definitions here and
the wiring ties in Settings. (Before you've connected, only Capture-time is available.)

---

## 9. Global settings

The Settings panel contains a handful of global (not-per-preset) controls. **Unlike preset
edits, these write to the device the moment you change them** — there is no Send step, and
the editor asks you to confirm the first change each session.

**Unbuffered Wiring Ties** — four hardware jumpers built into the router:

<img src="docs/img/card-ties.png" width="720">

- *Front/Rear Tie* — connects the front-panel Return 1 jack directly to the rear-panel
  Return 1 jack, letting the rear jack act as a pass-through.
- *IN1↔IN2 Tie* — parallels Returns 1 and 2.
- *IN1↔OUT2 Tie* — bypasses the router, connecting Return 1 direct to Send 2 (useful for
  impedance-sensitive pedals like some wahs).
- *IN2↔OUT3 Tie* — similar, Return 2 direct to Send 3.

**Global Device Settings** — device-wide MIDI settings:

<img src="docs/img/card-global.png" width="720">

- *MIDI Channel* (1–16) — the channel the router listens on for all DIN MIDI control
  (preset PC#s, loop on/off CCs, amp/gain/trim CCs — see the
  [MIDI appendix](#appendix-midi-implementation)). External controllers must transmit on
  this channel. Same as the front panel's MAIN MENU → Global → MIDI channel.
- *Sysex ID* — shown read-only (factory default 122); changing it could orphan external
  editors, so it stays front-panel-only.

Also in Settings:

- **Global Names** — names for the 16 Return channels, 16 Send channels, and 256 preset
  slots. Cosmetic labels used around the editor.
- **USB Direct Connection** — Connect / re-read the device, and the current USB status.
- **Backup & Restore** — load a saved `.syx` to view it, Push Config to write staged edits,
  Restore .syx to write a loaded backup to the device, or Clear the loaded data. See the next
  section.

---

## 10. Backup, restore, reset, safety

**Connect reads live — no dump needed.** Unlike the DIN editor, you never trigger a "Full
MIDI Dump." Clicking **Connect** pulls all 256 presets, the 30 loop definitions and the
wiring ties straight off the device every time.

**Save a `.syx` backup before bulk edits.** Although Connect reads live, it's still wise to
keep a file backup before a big session. Use **Backup & Restore → Load .syx…** to view a
saved backup; the bundled reference (`scripts/ARTIFACTS/lr_din_phase1.syx`) is the editor's
write base and a known-good snapshot of this device.

**Save editor state as JSON.** The toolbar's **💾 Save** exports the editor's current state —
including edits you haven't sent to the device — to a JSON file. This is *not* a device dump;
it's what's in the editor, handy for versioning your work-in-progress. **📂 Open** loads it back.

**Edit offline, then push.** You don't need the Router connected to work. Open the editor, make
your changes, and **💾 Save** them; the file captures every preset field (name, routing, mode,
trims, gains, amp switches, both loop groups). Later, with the Router plugged in:

1. **Connect** — so the editor knows the device's current state.
2. **📂 Open** your config — every preset that differs from the device is *staged*, shown with a
   yellow ● in the preset rail. Nothing has been written yet; click through and review.
3. **⇈ Push Config** — writes only the staged presets, and within them only the fields that
   actually differ. Presets already matching the device are skipped.

> **Older config files (saved before this feature) are treated as preset-names-only.** A bug in
> earlier builds meant Save read the *device's* copy rather than your unsent edits, so an offline
> save wrote out empty routing and placeholder gains. Those values are indistinguishable from a
> deliberate "no routes / these gains", so loading such a file stages only its preset names and
> leaves your routing, gains, modes and loop groups on the device untouched. Re-save once with
> this version to get a full-fidelity file.

**⇈ Push Config vs 🔄 Restore .syx.** Push Config writes *your staged editor state* — surgical,
reviewable, and only the presets you changed. Restore .syx is the blunt instrument: it writes a
whole `.syx` backup over every record on the device. Use Push Config for everyday work and
Restore only when you genuinely want a backup put back wholesale.

**Reset Preset.** The **⟲ Reset Preset** toolbar button stages the current preset back to
factory defaults (name `Preset #NNN`, Loop mode, no routes, trims 0, gains 127, no amp
overrides, empty loop groups). It only stages — review the fields, then **Send to LR** to
actually write it. Nothing goes to the device until you Send.

**Dirty-edit stashing.** Editor edits stay in memory as you switch presets. A yellow ● on a
preset row means unsaved edits. **↺ Revert** (in a panel's button bar) discards the current
preset's edits.

**Writes are surgical.** A normal **Send to LR** transmits only the fields you changed on the
target preset; the device acknowledges each write.

**Restore .syx is destructive.** **🔄 Restore .syx** writes *every* record from a loaded `.syx`
backup to the device — all 256 presets, the loop definitions and the wiring ties. Anything on the
Router that isn't in that backup is lost, and it cannot be cancelled partway.

It stays greyed out until you **Load .syx…**, and the server refuses the write otherwise. That
guard matters: Connect loads the *bundled write-base reference* (`scripts/ARTIFACTS/
lr_din_phase1.syx`) as its packet source and overlays your live device on top only for display.
Restoring straight after a Connect would therefore have written that bundled snapshot to your
device — reverting everything you'd since changed — which is exactly the footgun this prevents.
(Earlier versions exposed this as "Sync All" with no such guard.)

The EEPROM PID change from setup is reversible and backed up under `scripts/ARTIFACTS/`.

---

## 11. Troubleshooting

**Connect does nothing / "No `/dev/cu.usbserial` device."** The Router isn't enumerated as a
serial port. Check the USB-B cable is seated, the device is powered on, and that you did the
[one-time EEPROM PID change](#step-1--one-time-eeprom-pid-change-macos) (the device must be at FTDI
PID `0x6015`). Unplug/replug the cable and retry.

**Connect returns nothing / 0 bytes.** The device only answers the USB handshake from its
**normal preset screen**. Press **[sel]** on the device to leave Editor Mode or any menu, then
click Connect again.

**The device is stuck on `main - menu / A16 Ver 1.16`.** Hold **EXIT** for 3–5 seconds to
leave it. The Menu chord drops into this screen and it only exits via *hold-EXIT* —
power-cycling does **not** clear it. (It looks alarming but the device is fine.)

**"Send to LR" fails / "Router not found on USB."** You're not connected, or the cable was
unplugged. Click **🔌 Connect** and try again.

**Edited a preset but the device display didn't change.** Firmware only re-reads the active
preset when you *re-select* it. After a Send, tap the preset's button on the device (or step
to another preset and back) to refresh its display. The edit is stored correctly either way.

**Editor won't start / "Address already in use" on port 5005.** Another editor instance is
probably running — since v1.0.0 a second launch simply opens the running one in your browser.
If a *different* app owns the port, free it
(`lsof -nP -iTCP:5005 -sTCP:LISTEN -t | xargs kill`) or set `FAMC_PORT` to another port.

**Live ⇄ Capture-time toggle: "Live device" is greyed out.** You haven't connected yet, so
there's no live read — only the capture-time reference is available. Click Connect.

**🔄 Restore .syx is greyed out.** By design — it needs a backup to restore *from*. Use
**Load .syx…** first. Connecting alone doesn't arm it, because the packets Connect loads are
the bundled write-base reference, not a read of your device; restoring those would revert the
Router to that snapshot.

**Restore .syx reverted presets I'd changed on the device.** Expected — it writes every record
from the loaded backup, overwriting anything newer. To keep your current device state, push
per-preset with **Send to LR** or **⇈ Push Config** instead of restoring a backup.

**The device ignores my MIDI foot controller.** Check three things: the controller transmits
on the router's **MIDI channel** (Settings → Global Device Settings), the front-panel Global
setting **Allow MIDI CMDS** is YES (factory default), and you're using the loop CCs from the
[MIDI appendix](#appendix-midi-implementation) (defined loops are CC#71–100 — *not* the
button numbers).

---

## Appendix: What the original FAMC manual skips over

The official manual has all the technical information but is dense and describes the device,
not the workflow. Some things that took a while to figure out:

1. **"Loop" means pedal/device, not a recording loop.** The word shows up dozens of times
   with no glossary entry.
2. **Sends/Returns are named from the amp's perspective, not the router's.** An audio person
   would call them outputs and inputs; the manual uses the amp-loop names throughout.
3. **Slot 1 of each group is the input source.** The manual mentions this in one sentence on
   page 17 ("the first loop used in a group usually has an input only").
4. **Channels 1–2 and 15–16 don't have trim/gain hardware.** Channels 3–16 have trim pots,
   channels 7–14 have gain stages. Editing trim on ch 1–2 or gain outside 7–14 has no effect,
   but the menus don't lock you out.
5. **Loop Switch mode ≠ Mix/Route mode at the byte level.** The same preset-slot bytes are
   interpreted differently depending on the preset's mode. If you see odd results after a mode
   change, check Group 1/2 or routing carefully.

USB-specific notes for this editor:

6. **The Router speaks raw serial at 230400 baud over USB, not MIDI.** The 5-pin DIN ports
   are 31250-baud MIDI and are unrelated to the USB link — both work at once.
7. **Connect reads live; the bundled `.syx` is the write base.** Presets reflect the live
   device; loop definitions and wiring ties are read live too (and can be compared against the
   capture-time reference via the Source toggle).

The reverse-engineering story — how the USB protocol, the v6 preset format and the write
encoders were cracked — is in **[USB_DIRECT_MAC.md](USB_DIRECT_MAC.md)**.

---

## Appendix: MIDI Implementation

The router is fully controllable over its 5-pin **DIN MIDI IN** (independent of this
editor's USB link — both work at once). All commands must arrive on the router's global
**MIDI channel** (Settings → Global Device Settings, or front panel MAIN MENU → Global),
and the front-panel Global setting **Allow MIDI CMDS** must be YES (factory default).
From the official manual's MIDI Implementation chart (pp. 49–52):

| Feature | MIDI command | Data | Notes |
|---|---|---|---|
| Bank select | CC#0 | 0, 1 | bank 0 = presets 1–128, bank 1 = 129–256 |
| Preset change | PC# | 0–127 | recalls preset within current bank |
| Gain expression | CC#1–16 | 0–127 | assignable per preset (Gain MIDI CC#) |
| Amp switch ON / OFF | CC#17 / CC#18 | 1–4 | data byte = switch number |
| Amp switch toggle / momentary | CC#19 / CC#20 | 1–4 | data byte = switch number |
| Trim expression | CC#21–36 | 0–127 | assignable per preset (Trim MIDI CC#) |
| Group 1 slot 1–16 on/off | CC#37–52 | 0 / 127 | by slot position in the active preset |
| Group 2 slot 1–16 on/off | CC#53–68 | 0 / 127 | by slot position in the active preset |
| Defined loop 1–30 on/off | CC#71–100 | 0 / 127 | by loop definition number (CC = 70 + loop#) |
| Channel 7–14 volume | CC#107–114 | 0–127 | fixed expression mapping (CC = 100 + chan) |

So every loop in a preset can be switched remotely with no configuration: e.g. defined
Loop #05 toggles with CC#75 (127 = on, 0 = off). The complete worked rig — guitar in,
fourteen pedal loops on channels 2–15, output on Send 16, all MIDI-switchable — is
[Section 5](#5-the-big-one-a-14-pedal-midi-switchable-rig) of this guide, with a condensed
reference in **[docs/RIG_SETUP.md](docs/RIG_SETUP.md)**.
