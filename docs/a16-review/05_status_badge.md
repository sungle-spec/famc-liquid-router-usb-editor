# Patch 05 — Status badge = single source of truth (P1)

## Observed (UAT T03)
Header badge says **"NOT CONNECTED / no dump loaded"** while the activity log says
**"USB Direct: 256 live presets from /dev/cu.usbserial-LRXMUURQ"**. Two indicators,
two different truths. The badge is what a user trusts before pressing Send.

## Cause
The badge and the data‑loaded state are driven by separate flags that can drift.
(Classic: `connected` boolean set by one code path, `dumpLoaded` by another, the
badge reads `connected` but presets arrive via a path that only sets `dumpLoaded`.)

## Fix
Have the **server** own one connection state and broadcast it; the badge renders
only from that.

Server side (Socket.IO) — emit on every transition:
```python
def emit_conn_state():
    socketio.emit('conn_state', {
        'connected': bool(_serial_is_open()),     # real port state
        'port': _current_port or None,            # e.g. '/dev/cu.usbserial-LRXMUURQ'
        'presets': len(_presets) if _presets else 0,
        'source': _aux_source,                    # 'live' | 'capture'
    })
```
Call `emit_conn_state()` at the end of `/api/connect`, after a successful pull,
on disconnect/serial error, and on `aux_source` change.

Client side — one renderer, no other code touches the badge:
```javascript
socket.on('conn_state', (s) => {
  const el = document.querySelector('#statusBadge');
  if (s.connected) {
    el.classList.add('connected');
    el.querySelector('.line1').textContent = 'CONNECTED';
    el.querySelector('.line2').textContent =
      `${s.presets} presets · ${s.port || ''}`;
  } else {
    el.classList.remove('connected');
    el.querySelector('.line1').textContent = 'NOT CONNECTED';
    el.querySelector('.line2').textContent = 'click Connect';
  }
});
```

## Verify
- After Connect, badge shows CONNECTED + port + preset count, matching the log (T03 passes).
- Pull the cable → serial error path emits `connected:false` → badge flips immediately.
