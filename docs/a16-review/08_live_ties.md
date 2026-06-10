# Patch 08 — Signpost the "writes immediately" wiring ties (P2)

## Problem
The whole editor is edit‑locally‑then‑Send, **except** the four Unbuffered Wiring
Tie dropdowns in Settings, whose caption says they "transmit immediately to the
device (single cmd 0x0E global record)." A user trained on "nothing happens until
Send to LR" will change one and unknowingly write to hardware.

## Fix (two parts)

### 8a. Visual — mark them as live
Add the `live-pill` from Patch 07 to the section header:
```html
<h3>Unbuffered Wiring Ties (Global) <span class="live-pill">⚡ LIVE</span></h3>
<p class="hint">Changing a dropdown writes to the device immediately — no Send needed.</p>
```

### 8b. Behavioural — confirm the first time per session
Gate the change handler behind `uiConfirm` (from Patch 03), but only once per
session so it doesn't nag:
```javascript
let _tiesConfirmed = false;
async function onTieChange(tieName, value, revertFn) {
  if (!_tiesConfirmed) {
    const ok = await uiConfirm(
      'Wiring ties write to the device immediately (not on Send). Apply this change now?',
      {title: 'Live change', okText: 'Apply to device'}
    );
    if (!ok) { revertFn(); return; }   // put the dropdown back
    _tiesConfirmed = true;             // don't ask again this session
  }
  postTieChange(tieName, value);       // your existing /api/global_ties POST
  uiToast(`Tie ${tieName} → ${value} (written to device)`, 'ok');
}
```

## Verify
- The ties section visibly reads "LIVE".
- First tie change shows a confirm; subsequent ones in the same session don't.
- Cancelling restores the dropdown to its previous value.
