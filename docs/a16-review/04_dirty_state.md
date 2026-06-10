# Patch 04 — Reliable "dirty" (●) flag (P1)

## Observed failures (UAT)
- Preset **001 shows the ● dirty dot on a fresh load**, with no user edit.
- After reverting preset **010**, routing cleared but the **● stayed**.

So the dot is firing on something other than a genuine user edit, and Revert
isn't clearing it. In a hardware editor this is the most important signal —
"is what I'm about to Send different from the device?" — so it must be exact.

## Root‑cause hypotheses (pick whichever matches your client state model)
1. **Normalisation churn.** Dirty is being set when a preset is *loaded/decoded
   then re‑encoded*, and a byte differs (e.g. nibble round‑trip, default
   padding). That marks untouched presets dirty.
2. **Mutation, not intent.** Dirty is set on any programmatic field write during
   `loadPreset()` (populating the faders/dropdowns fires `change`/`input`
   handlers that are also the dirty‑setters).
3. **Revert clears data, not flag.** The Revert handler restores `current` from
   `pristine` but never resets `dirtyByPreset[idx]`.

## Fix pattern (dependency‑free)
Track a per‑preset `pristine` snapshot taken **once at load from the device**, and
compute dirty as a structural compare against `current` — only via real user input.

```javascript
// State shape (adapt names to your client):
//   pristine[idx] = deep copy of the preset exactly as read from the device
//   current[idx]  = working copy the UI mutates
//
// 1) Take the snapshot ONLY when data arrives from the device, never on UI populate:
function onPresetLoadedFromDevice(idx, presetObj) {
  pristine[idx] = structuredClone(presetObj);
  current[idx]  = structuredClone(presetObj);
  populateUI(current[idx], {silent: true});   // <-- silent: do not fire dirty
  refreshDirtyDot(idx);
}

// 2) populateUI must suppress dirty when it's the one writing the fields:
let SUPPRESS_DIRTY = false;
function populateUI(p, {silent=false} = {}) {
  SUPPRESS_DIRTY = silent;
  try { /* ...set all inputs/faders/dropdowns from p... */ }
  finally { SUPPRESS_DIRTY = false; }
}

// 3) Real user edits go through one mutate() that ignores programmatic writes:
function mutate(idx, applyFn) {
  if (SUPPRESS_DIRTY) return;          // change fired by populateUI, not the user
  applyFn(current[idx]);
  refreshDirtyDot(idx);
}

// 4) Dirty = structural difference (covers "edited back to original" -> clean):
function isDirty(idx) {
  if (!pristine[idx] || !current[idx]) return false;
  return JSON.stringify(current[idx]) !== JSON.stringify(pristine[idx]);
  // For large objects, compare field-by-field instead of JSON for speed.
}
function refreshDirtyDot(idx) {
  const row = document.querySelector(`#ptabs [data-idx="${idx}"]`);
  if (row) row.classList.toggle('dirty', isDirty(idx));
}

// 5) Revert restores AND re-evaluates the dot:
function revert(idx) {
  current[idx] = structuredClone(pristine[idx]);
  populateUI(current[idx], {silent: true});
  refreshDirtyDot(idx);                // now structurally equal -> dot clears
}
```

Key points:
- The `●` becomes a pure function of `current !== pristine`, so it can never get
  "stuck" — Revert makes them equal and the dot clears automatically.
- Editing a value and then setting it back to the original also clears the dot
  (a nice correctness bonus the current code can't do).
- `{silent:true}` on populate kills the false‑positive on fresh loads (fixes #001).

## Verify against the UAT cases
- Load #001 fresh → no dot (T09 passes).
- Edit Trim, dot appears; Revert, dot clears (T07/T08 pass, incl. #010).
- Edit a field then undo it by hand → dot clears.
