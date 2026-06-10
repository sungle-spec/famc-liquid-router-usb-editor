/* Patch 09 — Preset search / type-to-filter for the 256-row rail (P2)
 *
 * PROBLEM: 256 presets, no search, no jump-to-number. Reaching #137 is a scroll
 * marathon. This is the cheapest high-value UX win in the app.
 *
 * HOW TO USE:
 *   1. Ensure each preset row in #ptabs has data attributes the filter can read.
 *      If it doesn't already, add them when you build the rows:
 *        row.dataset.idx  = i;              // 1..256
 *        row.dataset.name = fullName;       // "ADA MP1 Class"
 *        row.dataset.nick = nickName;       // "MP1 Clas"
 *   2. Paste this block into the page <script>.
 *   3. Call installPresetSearch() once after the rail is built.
 *
 * Matching: number ("137"), full name, or nick — case-insensitive substring.
 * '/' focuses the box (wire from Patch 10). Esc clears it.
 */

function installPresetSearch() {
  const rail = document.querySelector('#ptabs');
  if (!rail || rail.querySelector('.preset-search')) return;

  // Insert a search box under the sticky "Presets (256)" header.
  const header = rail.querySelector('.ptabs-header') || rail.firstElementChild;
  const box = document.createElement('input');
  box.className = 'preset-search';
  box.type = 'search';
  box.placeholder = 'Filter # / name / nick…';
  box.setAttribute('aria-label', 'Filter presets');
  Object.assign(box.style, {
    width: 'calc(100% - 16px)', margin: '6px 8px', padding: '6px 8px',
    background: '#161616', border: '1px solid #3a3a3a', borderRadius: '5px',
    color: '#ddd', fontSize: '12px', fontFamily: 'inherit', boxSizing: 'border-box'
  });
  header.insertAdjacentElement('afterend', box);

  const rows = () => [...rail.querySelectorAll('[data-idx]')];

  function applyFilter(q) {
    const needle = q.trim().toLowerCase();
    let firstMatch = null;
    rows().forEach(r => {
      const hay = [
        String(r.dataset.idx),
        ('00' + r.dataset.idx).slice(-3),          // zero-padded "137"
        (r.dataset.name || '').toLowerCase(),
        (r.dataset.nick || '').toLowerCase()
      ].join(' ');
      const show = !needle || hay.includes(needle);
      r.style.display = show ? '' : 'none';
      if (show && !firstMatch) firstMatch = r;
    });
    // Optional: scroll the first match into view as you type.
    if (firstMatch && needle) firstMatch.scrollIntoView({block: 'nearest'});
  }

  box.addEventListener('input', () => applyFilter(box.value));
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { box.value = ''; applyFilter(''); box.blur(); }
    if (e.key === 'Enter') {
      // Enter on an exact number jumps to (loads) that preset.
      const n = parseInt(box.value, 10);
      if (!isNaN(n) && n >= 1 && n <= 256) {
        const row = rail.querySelector(`[data-idx="${n}"]`);
        if (row) row.click();
      } else {
        const first = rows().find(r => r.style.display !== 'none');
        if (first) first.click();
      }
    }
  });

  // expose for the '/' shortcut in Patch 10
  window.focusPresetSearch = () => { box.focus(); box.select(); };
}
