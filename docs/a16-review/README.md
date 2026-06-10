# app_patches — apply in this order

These implement the fixes from `../IMPROVEMENT_PLAN.md`. Line numbers are against
`app.py` as of 2026‑06‑10 (CORS @747, run/bind @2895). Re‑check if the file moved.

| # | File | Severity | Type | Touches |
|---|------|----------|------|---------|
| 01 | `01_bind_localhost.md` | P0 | py | `socketio.run` host |
| 02 | `02_cors_and_csrf.md` | P0 | py + js | CORS, origin guard, CSRF, `send_raw` gate |
| 03 | `03_modal_and_toast.js` | P1 | js (drop‑in) | replaces `confirm`/`alert` |
| 04 | `04_dirty_state.md` | P1 | js (guidance) | dirty ● correctness |
| 05 | `05_status_badge.md` | P1 | py + js | badge single source of truth |
| 06 | `06_vendor_socketio.md` | P1 | py + html | offline Socket.IO |
| 07 | `07_button_semantics.css` | P2 | css (drop‑in) | toolbar colour = risk |
| 08 | `08_live_ties.md` | P2 | js + html | signpost live wiring ties |
| 09 | `09_preset_search.js` | P2 | js (drop‑in) | 256‑preset filter |
| 10 | `10_keyboard_shortcuts.js` | P2 | js (drop‑in) | shortcuts |

## Fastest safe path
1. Apply **01** + **02** + **06** (security + offline). Restart, run `verify_security.sh`.
2. Drop in **03**, migrate `confirm`/`alert` call sites.
3. Apply **04** + **05** (trust signals).
4. Sprinkle **07**–**10** (UX) when convenient.

## Drop‑in vs guidance
- **Drop‑in** (`.js`/`.css`): paste verbatim, then wire the few hook calls noted at the
  bottom of each file. No logic decisions needed.
- **Guidance** (`.md`): I couldn't read your full client state model from the page,
  so these give the exact pattern + code to adapt to your function names. They're
  short and mechanical.

## After applying
Run the UAT matrix in `../IMPROVEMENT_PLAN.md` §5. The ❌ rows (T03, T05, T09,
T17, T18, T19, T20) should flip to ✅. The ⚠ WRITE rows (T21–T25) still need a
device + a fresh `.syx` backup.
