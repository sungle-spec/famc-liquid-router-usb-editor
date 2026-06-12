# Rig recipe: guitar in, 14 MIDI-switchable pedal loops, one output

The full settings for this setup on the Liquid Router A-16:

- **Guitar** into the router
- **Channels 2–15**: fourteen individual pedals, each in its own loop
- **Channel 16**: the output (amp / next stage)
- **Every pedal loop switchable on/off over MIDI**

Everything below can be built in this editor (loop definitions, the preset, init
states) — the per-loop MIDI CC numbers are fixed in the device firmware, so once
the loops are defined there is nothing extra to "assign" for MIDI control. The
device's global **MIDI channel** can be set from the editor's Settings panel
(Global Device Settings card) or on the front panel (MAIN MENU → Global).

## 1. Physical wiring

| What | Jack |
|---|---|
| Guitar | Front-panel **CHAN 1 INPUT** (= Return 1) |
| Pedal k (k = 2…15) | **Send k** → pedal IN, pedal OUT → **Return k** |
| Output (amp/next stage) | **Send 16** |

Hardware notes (official manual, Hardware Overview + Specifications):

- Hi-Z inputs are channels **1, 2 and 7** — put your most impedance-sensitive
  pedal (fuzz, vintage wah) on channel 2 or 7.
- Trim (input attenuation) exists on channels 3–16; Gain (output boost) on
  sends 7–14 only; balanced TRS outputs are sends 7–14. Send 16 is unbalanced.

## 2. Loop definitions (Loops panel — once per rig)

| Loop # | Full Name | Channel | Spill | Notes |
|---|---|---|---|---|
| 01 | GTR In | 1 | NO | Return-only — the guitar is the signal source |
| 02–15 | each pedal's name | 2–15 (same number as the loop) | YES for delay/reverb, else NO | Send+Return pair |
| 16 | Output | 16 | NO | Send-only — the destination |

Click each row's **SEND** button after editing it. Loop definitions are global —
shared by all 256 presets.

## 3. The preset (Settings panel)

- **Mode** = `Loop / Switcher`
- **Group 1 Loop Sequence** (all 16 slots used):

| Slot | Loop | Init State |
|---|---|---|
| 1 | 01 \| GTR In | ON (see quirk below) |
| 2–15 | 02–15 (your pedals, in chain order) | your choice per pedal |
| 16 | 16 \| Output | ON |

- **Group 2**: unused (slot 1 = DISABLE).
- Name the preset, then **⬆ Send to LR**.

Reorder slots 2–15 in other presets to change the effect order — same wiring,
same loop definitions, different chain per preset.

**Slot-1 firmware quirk:** the first assigned slot of each group always loads
bypassed (dim button) regardless of its init state. Tap button 1 on the device
after a preset change — or send MIDI CC#71 value 127 (defined-loop form) /
CC#37 value 127 (slot form) to switch the guitar input in remotely.

## 4. MIDI control of the loops

Native firmware feature over the 5-pin **DIN MIDI IN**, independent of the USB
editor. Requirements: the sender must transmit on the router's **MIDI channel**
(Settings → Global Device Settings, or front panel MAIN MENU → Global) and
**Allow MIDI CMDS = YES** (the factory default, front-panel only).

For this rig, the defined-loop CCs are the natural choice (loop number = CC −
70, independent of slot position):

| Loop | What | CC# | Value |
|---|---|---|---|
| 01 | GTR In | CC#71 | 127 = ON, 0 = OFF |
| 02–15 | pedals | **CC#72 … CC#85** | 127 = ON, 0 = OFF |
| 16 | Output | CC#86 | 127 = ON, 0 = OFF |

## 5. Full MIDI implementation chart (official manual pp. 49–52)

| Feature | MIDI command | Data | Notes |
|---|---|---|---|
| Bank select | CC#0 | 0, 1 | bank 0 = presets 1–128, bank 1 = 129–256 |
| Preset change | PC# | 0–127 | recalls preset within current bank |
| Gain expression | CC#1–16 | 0–127 | assignable per preset (Gain MIDI CC#) |
| Amp switch ON / OFF | CC#17 / CC#18 | 1–4 | data byte = switch number |
| Amp switch toggle / momentary | CC#19 / CC#20 | 1–4 | data byte = switch number |
| Trim expression | CC#21–36 | 0–127 | assignable per preset (Trim MIDI CC#) |
| Group 1 slot 1–16 on/off | CC#37–52 | 0 / 127 | slot-position form |
| Group 2 slot 1–16 on/off | CC#53–68 | 0 / 127 | slot-position form |
| **Defined loop 1–30 on/off** | **CC#71–100** | 0 / 127 | loop-definition form (CC = 70 + loop#) |
| Channel 7–14 volume | CC#107–114 | 0–127 | fixed expression mapping (CC = 100 + chan) |
