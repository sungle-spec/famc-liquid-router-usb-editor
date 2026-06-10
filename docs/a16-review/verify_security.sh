#!/bin/bash
# verify_security.sh — confirm the P0 fixes (Patches 01 + 02) actually landed.
# Run with the editor started normally (NOT --debug) on 127.0.0.1:5005.
#
#   bash verify_security.sh
#
# Exit 0 = all checks pass. Any FAIL = re-check the corresponding patch.

set -u
PASS=0; FAIL=0
ok(){ echo "  PASS: $1"; PASS=$((PASS+1)); }
no(){ echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "== FAMC editor security verification =="

# 1) Localhost reachable
if curl -fsS -m 3 http://127.0.0.1:5005/ >/dev/null 2>&1; then
  ok "editor reachable on 127.0.0.1:5005"
else
  no "editor NOT reachable on localhost — is it running?"
fi

# 2) NOT bound to all interfaces — try the machine's LAN IP
LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}')
if [ -n "${LAN_IP:-}" ] && [ "$LAN_IP" != "127.0.0.1" ]; then
  if curl -fsS -m 3 "http://$LAN_IP:5005/" >/dev/null 2>&1; then
    no "reachable on LAN IP $LAN_IP — still bound to 0.0.0.0 (apply Patch 01)"
  else
    ok "not reachable on LAN IP $LAN_IP (localhost-only bind)"
  fi
else
  echo "  SKIP: could not determine a LAN IP to test the bind"
fi

# 3) Cross-origin POST should be rejected (origin guard / CSRF)
CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 3 \
  -X POST -H 'Origin: http://evil.example' \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:5005/api/clear 2>/dev/null)
if [ "$CODE" = "403" ]; then
  ok "cross-origin POST /api/clear -> 403"
else
  no "cross-origin POST /api/clear -> $CODE (expected 403; apply Patch 02)"
fi

# 4) POST without CSRF token should be rejected even from local origin
CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 3 \
  -X POST -H 'Origin: http://localhost:5005' \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:5005/api/clear 2>/dev/null)
if [ "$CODE" = "403" ]; then
  ok "local POST without CSRF token -> 403"
else
  no "local POST without token -> $CODE (expected 403; apply Patch 02c/02d)"
fi

# 5) send_raw disabled in normal mode
CODE=$(curl -s -o /dev/null -w '%{http_code}' -m 3 \
  -X POST -H 'Origin: http://localhost:5005' \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:5005/api/send_raw 2>/dev/null)
if [ "$CODE" = "404" ] || [ "$CODE" = "403" ]; then
  ok "/api/send_raw disabled in normal mode ($CODE)"
else
  no "/api/send_raw -> $CODE (expected 404 unless --debug; apply Patch 02e)"
fi

# 6) No external CDN reference in the served page
if curl -fsS -m 3 http://127.0.0.1:5005/ 2>/dev/null | grep -q 'cdnjs.cloudflare.com'; then
  no "page still references cdnjs (apply Patch 06)"
else
  ok "no cdnjs reference in served page (vendored Socket.IO)"
fi

echo "== $PASS passed, $FAIL failed =="
[ "$FAIL" -eq 0 ]
