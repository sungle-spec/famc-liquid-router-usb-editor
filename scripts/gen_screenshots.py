#!/usr/bin/env python3
"""Generate the USER_GUIDE.md screenshots — reproducibly, with no hardware.

Boots the editor on a scratch port, loads the bundled reference dump through the
API, then drives the UI headlessly (Playwright) staging the guide's worked
examples client-side (nothing is written anywhere — there is no device).
PNGs land in docs/img/ at 2x scale.

    pip install playwright && playwright install chromium
    python scripts/gen_screenshots.py            # writes docs/img/*.png

Re-run after UI changes so the guide never drifts from the app.
"""
import json, os, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
OUT  = os.path.join(REPO, 'docs', 'img')
PORT = int(os.environ.get('FAMC_SHOT_PORT', '5099'))
BASE = f'http://127.0.0.1:{PORT}'
DIN  = os.path.join(HERE, 'ARTIFACTS', 'lr_din_phase1.syx')

# ── Example data staged in the UI (matches the guide's scenarios) ───────────────
EXAMPLE_A_DEFS = [   # (loop#, full, nick, channel, spill)
    (1, 'GTR In', 'GTR', 1, False),
    (5, 'Fuzz', 'FUZZ', 5, False),
    (7, 'Delay', 'DLY', 7, True),
    (15, 'Amp 1', 'AMP1', 15, False),
]
EXAMPLE_A_G1 = [(1, 'on'), (5, 'off'), (7, 'off'), (15, 'on')]   # slots 1-4

RIG14_DEFS = ([(1, 'GTR In', 'GTR', 1, False)] +
              [(n, nm, nk, n, sp) for n, nm, nk, sp in [
                  (2, 'Wah', 'WAH', False), (3, 'Comp', 'COMP', False),
                  (4, 'Octave', 'OCT', False), (5, 'Fuzz', 'FUZZ', False),
                  (6, 'Drive 1', 'OD1', False), (7, 'Drive 2', 'OD2', False),
                  (8, 'EQ', 'EQ', False), (9, 'Phaser', 'PHASE', False),
                  (10, 'Chorus', 'CHOR', True), (11, 'Flanger', 'FLNG', True),
                  (12, 'Tremolo', 'TREM', False), (13, 'Delay', 'DLY', True),
                  (14, 'Reverb', 'VERB', True), (15, 'Volume', 'VOL', False)]] +
              [(16, 'Output', 'OUT', 16, False)])


def wait_up():
    for _ in range(60):
        try:
            urllib.request.urlopen(f'{BASE}/api/state', timeout=1); return
        except Exception:
            time.sleep(0.5)
    sys.exit('editor did not come up')


def load_reference():
    tok = json.loads(urllib.request.urlopen(f'{BASE}/api/csrf').read())['token']
    req = urllib.request.Request(f'{BASE}/api/load_bytes',
        data=json.dumps({'bytes': list(open(DIN, 'rb').read())}).encode(),
        headers={'Content-Type': 'application/json', 'X-CSRF-Token': tok})
    r = json.loads(urllib.request.urlopen(req).read())
    assert r.get('ok'), r


def stage_defs(page, defs):
    page.evaluate('''(defs) => {
        for (const [n, full, nick, ch, spill] of defs) {
            Object.assign(loopdefs[n-1] ||= {}, {
                full_name: full, nick_name: nick, channel: ch, spill: spill});
        }
        renderLoopDefsPanel();
    }''', defs)


def stage_group1(page, slots):
    page.evaluate('''(slots) => {
        pstate.loop_g1 = Array.from({length: 16}, () => ({loop: 0, init: 'off'}));
        slots.forEach(([loop, init], i) => { pstate.loop_g1[i] = {loop, init}; });
        pstate.loop_g2 = Array.from({length: 16}, () => ({loop: 0, init: 'off'}));
        renderLoopGroups();
    }''', slots)


def main():
    os.makedirs(OUT, exist_ok=True)
    env = dict(os.environ, FAMC_NO_BROWSER='1', FAMC_PORT=str(PORT))
    srv = subprocess.Popen([sys.executable, os.path.join(REPO, 'app.py')], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_up(); load_reference()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            page = p.chromium.launch().new_page(
                viewport={'width': 1280, 'height': 820}, device_scale_factor=2)
            page.goto(BASE); page.wait_for_timeout(1200)
            shot = lambda name: page.screenshot(path=os.path.join(OUT, name))
            crop = lambda sel, name, **kw: page.locator(sel, **kw).first.screenshot(
                path=os.path.join(OUT, name))

            page.get_by_text('Got it').click()          # dismiss the risk banner
            page.wait_for_timeout(300)

            # ── chrome / navigation ─────────────────────────────────────────
            shot('overview.png')
            crop('.tb', 'toolbar.png')
            crop('.lcd-row', 'lcd.png')
            crop('#ptabs', 'preset-rail.png')
            page.locator('#ptabs input').fill('ADA')
            page.wait_for_timeout(200)
            crop('#ptabs', 'preset-rail-filter.png')
            page.locator('#ptabs input').fill('')
            page.keyboard.press('Escape'); page.wait_for_timeout(200)

            # ── settings cards ──────────────────────────────────────────────
            crop('#card-identity', 'card-identity.png')
            crop('.card', 'card-mode-amps.png', has_text='Preset Mode')
            crop('.card', 'card-ties.png', has_text='Unbuffered Wiring Ties')
            crop('.card', 'card-global.png', has_text='Global Device Settings')

            # ── Example A: 3-pedal chain (guide §5) ─────────────────────────
            stage_defs(page, EXAMPLE_A_DEFS)
            page.evaluate("showPanel('loopdefs')"); page.wait_for_timeout(300)
            crop('#pnl-loopdefs', 'loops-example-a.png')
            stage_group1(page, EXAMPLE_A_G1)
            page.evaluate("""
                pstate.name_full='CLEAN'; pstate.name_nick='CLEAN';
                pstate.mode='loop';
                document.getElementById('pp-name').value='CLEAN';
                document.getElementById('pp-nick').value='CLEAN';
                document.getElementById('pp-mode').value='loop';
                showPanel('settings');
            """)
            page.wait_for_timeout(300)
            crop('.card', 'groups-example-a.png', has_text='Group 1 Loop Sequence')
            page.evaluate("showPanel('device')"); page.wait_for_timeout(400)
            crop('#pnl-device', 'device-example-a.png')

            # ── trim / gain faders ──────────────────────────────────────────
            page.evaluate('''() => {
                pstate.trim  = [0,0,2,4,0,6,0,8,3,0,12,0,5,0,33,0];
                pstate.gains = [112,112,112,112,112,112,127,104,96,112,120,88,112,112,112,112];
                showPanel('trim');
            }'''); page.wait_for_timeout(300)
            crop('#pnl-trim', 'trim-panel.png')
            page.evaluate("showPanel('gain')"); page.wait_for_timeout(300)
            crop('#pnl-gain', 'gain-panel.png')

            # ── Example E: parallel split in Mix/Route (guide §6) ───────────
            page.evaluate('''() => {
                pstate.mode = 'route';
                document.getElementById('pp-mode').value = 'route';
                conns.length = 0;
                addConn(1,5); addConn(1,4); addConn(5,14); addConn(4,14); addConn(8,13);
                showPanel('routes');
            }'''); page.wait_for_timeout(600)
            shot('routes-example-e.png')

            # ── the 14-pedal MIDI rig (docs/RIG_SETUP.md) ───────────────────
            stage_defs(page, RIG14_DEFS)
            page.evaluate("showPanel('loopdefs')"); page.wait_for_timeout(300)
            crop('#pnl-loopdefs', 'rig14-loops.png')
            stage_group1(page, [(n, 'on' if n in (1, 16) else 'off')
                                for n in range(1, 17)])
            page.evaluate('''() => {
                pstate.mode='loop'; document.getElementById('pp-mode').value='loop';
                showPanel('settings');
            }'''); page.wait_for_timeout(300)
            crop('.card', 'rig14-group1.png', has_text='Group 1 Loop Sequence')
            page.evaluate("showPanel('device')"); page.wait_for_timeout(400)
            crop('#pnl-device', 'rig14-device.png')

            # ── activity log ────────────────────────────────────────────────
            page.evaluate("showPanel('log')"); page.wait_for_timeout(300)
            shot('log-panel.png')

    finally:
        srv.terminate()
    print(f'wrote {len(os.listdir(OUT))} files to {OUT}')


if __name__ == '__main__':
    main()
