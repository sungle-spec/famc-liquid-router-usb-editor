# Patch 06 — Vendor the Socket.IO client (works offline) (P1)

## Why
The page loads the Socket.IO client from `cdnjs.cloudflare.com`. This editor runs
**next to a rack, often with no internet** (gig, rehearsal room, studio). No CDN =
no live updates / no `restore_progress` events = the app looks broken. A paid tool
must not depend on Cloudflare being reachable.

## Steps

1. Download the exact version once (matches the API you already use, 4.7.x):
   ```bash
   mkdir -p vendor
   curl -L -o vendor/socket.io.min.js \
     https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.min.js
   ```
   Commit `vendor/socket.io.min.js` to the repo.

2. Serve it from Flask. Add this route (anywhere among the routes):
   ```python
   import os
   from flask import send_file

   @app.route('/vendor/socket.io.min.js')
   def _vendor_socketio():
       path = os.path.join(os.path.dirname(__file__), 'vendor', 'socket.io.min.js')
       return send_file(path, mimetype='application/javascript')
   ```

3. In the inline HTML, swap the script tag:
   **Before:**
   ```html
   <script src="https://cdnjs.cloudflare.com/ajax/libs/socket.io/4.7.2/socket.io.min.js"></script>
   ```
   **After:**
   ```html
   <script src="/vendor/socket.io.min.js"></script>
   ```

## Verify
- Disable networking on the Mac, reload `:5005` → editor is fully functional,
  `io()` connects, progress events still fire (UAT T18 passes).
- (Bonus) the page now has **zero** external requests — good for the CORS/privacy story too.
