# Patch 01 — Bind to localhost only (P0)

## What
Stop the editor listening on every network interface.

## File / line
`app.py`, the `socketio.run(...)` call (was **line 2895**).

## Change
**Before:**
```python
    socketio.run(app, host='0.0.0.0', port=5005, debug=False, allow_unsafe_werkzeug=True)
```

**After:**
```python
    import os
    # Default to localhost-only. Override with FAMC_HOST=0.0.0.0 *only* if you
    # explicitly want LAN access and understand the editor is unauthenticated.
    host = os.environ.get('FAMC_HOST', '127.0.0.1')
    socketio.run(app, host=host, port=5005, debug=False, allow_unsafe_werkzeug=True)
```

## Why
`0.0.0.0` exposes the editor — including its unauthenticated write endpoints — to
everyone on the same Wi‑Fi (venue, studio, hotel). `127.0.0.1` makes it reachable
only from the same machine, which is what every doc already claims. The env‑var
escape hatch keeps LAN access possible for power users who opt in deliberately.

## Verify
From another machine on the same network:
```
curl -m 3 http://<your-lan-ip>:5005/   # should now time out / refuse
```
From the same machine:
```
curl -m 3 http://127.0.0.1:5005/        # should still return the page
```
