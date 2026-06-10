# Patch 02 — Lock down CORS + Origin allow‑list + CSRF token + gate send_raw (P0)

This is the core security patch. It does four things:

1. Restrict Socket.IO CORS to the two local origins.
2. Reject any HTTP request whose `Origin`/`Host` isn't local (blocks DNS‑rebinding / other‑site `fetch`).
3. Mint a per‑process CSRF token, inject it into the page, and require it on every state‑changing POST.
4. Disable `/api/send_raw` unless launched with `--debug`.

All of it is mechanical and self‑contained. Apply the blocks in order.

---

## 2a. CORS — restrict origins
**File:** `app.py` (was **line 747**).

**Before:**
```python
socketio = SocketIO(app, cors_allowed_origins='*', async_mode='threading')
```

**After:**
```python
ALLOWED_ORIGINS = ['http://127.0.0.1:5005', 'http://localhost:5005']
socketio = SocketIO(app, cors_allowed_origins=ALLOWED_ORIGINS, async_mode='threading')
```

---

## 2b. CSRF token + Origin guard
Add this block once, **after** `app = Flask(__name__)` and the `socketio = …` line,
and before the first `@app.route`:

```python
import secrets
from functools import wraps
from flask import abort, Response

# Per-process secret. A fresh token each launch is fine for a single-user local tool.
CSRF_TOKEN = secrets.token_urlsafe(32)
DEBUG_ENDPOINTS = False  # flipped on by --debug at startup (see Patch: __main__)

_LOCAL_HOSTS = {'127.0.0.1:5005', 'localhost:5005', '127.0.0.1', 'localhost'}

def _is_local_request():
    """Reject requests whose Origin (preferred) or Host header isn't local.
    Blocks another website's JS from driving this server."""
    origin = request.headers.get('Origin')
    if origin is not None:
        # e.g. 'http://localhost:5005' -> 'localhost:5005'
        netloc = origin.split('://', 1)[-1]
        return netloc in _LOCAL_HOSTS
    # No Origin header (e.g. same-origin GET, curl): fall back to Host.
    return (request.host or '') in _LOCAL_HOSTS

def require_local_csrf(fn):
    """Decorator for state-changing routes: must be local AND carry the token."""
    @wraps(fn)
    def _wrap(*a, **kw):
        if not _is_local_request():
            abort(403, 'non-local origin')
        token = request.headers.get('X-CSRF-Token') or (request.json or {}).get('_csrf') \
                if request.is_json else request.headers.get('X-CSRF-Token')
        if token != CSRF_TOKEN:
            abort(403, 'bad or missing CSRF token')
        return fn(*a, **kw)
    return _wrap

@app.route('/api/csrf')
def _api_csrf():
    # Only handed out to local callers; the page fetches this on load.
    if not _is_local_request():
        abort(403)
    return jsonify({'token': CSRF_TOKEN})
```

---

## 2c. Apply the guard to every state‑changing route
Add `@require_local_csrf` directly under the `@app.route(...)` line of each of these
(all confirmed present in app.py):

```
/api/connect          (POST)   -> @require_local_csrf
/api/load_bytes       (POST)   -> @require_local_csrf
/api/write_preset     (POST)   -> @require_local_csrf
/api/aux_source       (POST)   -> @require_local_csrf   # GET can stay open
/api/global_ties      (POST)   -> @require_local_csrf   # GET can stay open
/api/write_loopdef    (POST)   -> @require_local_csrf
/api/restore_all      (POST)   -> @require_local_csrf   # Sync All — destructive
/api/clear            (POST)   -> @require_local_csrf
/api/send_raw         (POST)   -> @require_local_csrf   # + debug gate, see 2e
```

Example:
```python
@app.route('/api/restore_all', methods=['POST'])
@require_local_csrf
def restore_all():
    ...
```

GET‑only read routes (`/`, `/api/ports`, `/api/preset/<idx>`, `/api/loopdefs`,
`/api/log`, `/api/csrf`) don't need the token, but they ARE still protected from
other origins by the CORS change in 2a and by `_is_local_request()` if you choose
to add it to them too (recommended for `/api/preset` since it leaks your rig).

---

## 2d. Send the token to the client
In the inline HTML template, near the top of the page `<script>`, fetch the token
once and attach it to every POST. Minimal, dependency‑free:

```javascript
// --- CSRF: fetch token on load, attach to all same-origin POSTs ---
window.__csrf = null;
fetch('/api/csrf').then(r => r.json()).then(j => { window.__csrf = j.token; });

const _origFetch = window.fetch;
window.fetch = function (url, opts = {}) {
  const isPost = (opts.method || 'GET').toUpperCase() === 'POST';
  const local = typeof url === 'string' && (url.startsWith('/') || url.includes('localhost:5005') || url.includes('127.0.0.1:5005'));
  if (isPost && local && window.__csrf) {
    opts.headers = Object.assign({}, opts.headers, { 'X-CSRF-Token': window.__csrf });
  }
  return _origFetch(url, opts);
};
```

(If your client builds requests some other way, just add the
`X-CSRF-Token: window.__csrf` header to each POST.)

---

## 2e. Debug‑gate /api/send_raw
Replace the body guard of the `send_raw` handler (was **line 958**) so it 404s unless
launched in debug mode:

```python
@app.route('/api/send_raw', methods=['POST'])
@require_local_csrf
def send_raw():
    if not DEBUG_ENDPOINTS:
        abort(404)
    ...  # existing implementation
```

And in `__main__`, parse a flag (keep it off by default):
```python
if __name__ == '__main__':
    import sys
    DEBUG_ENDPOINTS = '--debug' in sys.argv
    ...
    # (host binding from Patch 01)
```

> Because `DEBUG_ENDPOINTS` is read inside the handler, assign it on the module
> global (e.g. `globals()['DEBUG_ENDPOINTS'] = '--debug' in sys.argv`) so the route sees it.

## Verify
- From another site's console: `fetch('http://localhost:5005/api/clear',{method:'POST'})` → **403**.
- Normal in‑app actions still work (token attached automatically).
- `curl -X POST http://127.0.0.1:5005/api/send_raw` → **404** unless started with `--debug`.
