"""HTTP/security tests for the local editor. No hardware required."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('FAMC_NO_BROWSER', '1')
import app  # noqa: E402


def _client():
    app.app.config['TESTING'] = True
    return app.app.test_client()


def test_vendor_serves_socketio():
    r = _client().get('/vendor/socket.io.min.js')
    assert r.status_code == 200
    assert b'Socket.IO' in r.data


def test_vendor_rejects_path_traversal():
    c = _client()
    # Encoded traversal must not escape vendor/. A normalised `/vendor/../app.py`
    # may be rewritten by the client to `/` — that is fine as long as app.py
    # source is not served.
    r = c.get('/vendor/../app.py')
    assert b'def vendor_file' not in r.data
    assert not r.data.startswith(b'"""')
    for path in (
        '/vendor/..%2fapp.py',
        '/vendor/%2e%2e/app.py',
        '/vendor/..%2fscripts/ARTIFACTS/eeprom_backup_87c1.bin',
    ):
        r = c.get(path)
        assert r.status_code == 404, path
        assert b'def vendor_file' not in r.data


def test_nonlocal_host_rejected_on_reads():
    c = _client()
    for path in ('/', '/api/state', '/api/loopdefs', '/api/log', '/api/preset/0',
                 '/api/summary', '/api/names', '/vendor/socket.io.min.js'):
        r = c.get(path, headers={'Host': 'evil.example'})
        assert r.status_code == 403, path


def test_log_rejects_non_integer_since():
    r = _client().get('/api/log?since=abc')
    assert r.status_code == 200
    body = r.get_json()
    assert 'entries' in body


def test_offline_reference_loads_without_arming_restore():
    n = app.load_offline_reference()
    assert n == 256
    state = app.conn_state()
    assert state['loaded'] is True
    assert state['presets'] == 256
    assert state['restore_src'] is None
    assert state['source'] == 'reference'
    preset = app.dump_map[0]
    assert preset.get('raw')


def test_edits_need_a_connected_router(monkeypatch):
    """The reference is loaded from launch, so writes must wait for Connect."""
    sent = []
    monkeypatch.setattr(app, 'usb_find_port', lambda: '/dev/fake')
    monkeypatch.setattr(app, 'tx', lambda data, **kw: sent.append(bytes(data)) or True)
    monkeypatch.setattr(app, '_connected', False)
    app.load_offline_reference()
    c = _client()
    headers = {'X-CSRF-Token': app.CSRF_TOKEN}
    writes = [
        ('/api/write_preset', {'preset_idx': 0, 'name_nick': 'CHANGED'}, 512),
        ('/api/global_ties', {'ties': {'front_rear': True}}, 512),
        ('/api/global_config', {'config': {'midi_channel': 5}}, 512),
        ('/api/write_loopdef', {'idx': 0, 'nick_name': 'CHANGED'}, 132),
    ]
    for path, body, _ in writes:
        r = c.post(path, json=body, headers=headers).get_json()
        assert not r['ok'], path
        assert 'Connect' in r['error'], path
    assert sent == []

    monkeypatch.setattr(app, '_connected', True)
    for path, body, size in writes:
        assert c.post(path, json=body, headers=headers).get_json()['ok'], path
        assert len(sent.pop()) == size, path
    app.load_offline_reference()
