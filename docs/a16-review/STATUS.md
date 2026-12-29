# a16-review — implementation status

This folder is the archived external review of the editor (security / reliability / UX /
commercial roadmap) plus its drop-in patches. It was **implemented in full** on 2026-06-10
(everything except the one consciously-deferred item), so the patches here are kept for
provenance and reference, not as outstanding work.

| Review area | Status | Commit |
|---|---|---|
| P0 security — localhost bind, CORS allow-list, Origin+CSRF guard, `send_raw` `--debug` gate, vendored Socket.IO | ✅ done | `bca3744` |
| P1 reliability — in-page modals/toasts, accurate dirty ● flag, status-badge single source of truth | ✅ done | `4989acd` |
| P2 UX — risk-based button colours, preset search, keyboard shortcuts, live-ties pill, channel legends + trim labels | ✅ done | `24afbe3` |
| §4 commercial — cross-platform port discovery, LICENSE + risk disclaimer, protocol unit tests, EEPROM wizard, PyInstaller spec | ✅ done | `4b703e4` |

**Verification:** `bash docs/a16-review/verify_security.sh` → 6/6 pass; `pytest tests/` → green.

A later audit (this repo) also closed `/vendor/` path traversal, applied the local
Host/Origin guard to GET routes, stopped hardcoding port 5005 in the CSRF fetch
helper, and replaced the constant Flask `SECRET_KEY`.

## Deferred / needs the user
- **§4.4 Web Serial** — a zero-backend Chrome rewrite. Consciously *not* built: it would
  reimplement the protocol in JS and undo the backend hardening above. It remains the long-term
  "no install, no server" alternative — a separate project.
- **Per-OS verification** — Windows/Linux port discovery, the live EEPROM rewrite, and
  **signing/notarizing** the packaged app need the actual target machines + a signing identity.

See [TODO.md](../../TODO.md) §4c for the running record.
