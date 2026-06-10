/* Patch 10 — Keyboard shortcuts (P2)
 *
 * PROBLEM: no global key handler at all (confirmed window.onkeydown == null).
 * For a hand-built app this size, shortcuts are nearly free and a big quality cue.
 *
 * SHORTCUTS:
 *   ↑ / ↓ or [ / ]   prev / next preset
 *   /                focus the preset search box (Patch 09)
 *   Ctrl/Cmd + S     Save editor state to JSON (prevents browser Save dialog)
 *   Ctrl/Cmd + Enter Send current preset to LR (with confirm)
 *   Esc              close modal / clear search (handled in their own code)
 *
 * HOW TO USE:
 *   - Paste into the page <script>.
 *   - Wire the four hook functions to your existing handlers (see bottom).
 *   - Call installShortcuts() once on load.
 *
 * SAFE-GUARD: shortcuts are ignored while typing in an input/textarea/select,
 * so they never hijack name editing or fader value entry.
 */

function installShortcuts(hooks) {
  const h = Object.assign({
    prevPreset: () => {},
    nextPreset: () => {},
    focusSearch: () => (window.focusPresetSearch && window.focusPresetSearch()),
    saveJson: () => {},
    sendToLR: () => {},
  }, hooks || {});

  function typingInField(e) {
    const t = e.target;
    if (!t) return false;
    const tag = (t.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || t.isContentEditable;
  }

  document.addEventListener('keydown', (e) => {
    const mod = e.metaKey || e.ctrlKey;

    // Save JSON — works even from a field, and must beat the browser dialog.
    if (mod && (e.key === 's' || e.key === 'S')) {
      e.preventDefault();
      h.saveJson();
      return;
    }
    // Send to LR — Ctrl/Cmd+Enter.
    if (mod && e.key === 'Enter') {
      e.preventDefault();
      h.sendToLR();
      return;
    }

    if (typingInField(e)) return;   // below here: only when NOT typing

    switch (e.key) {
      case 'ArrowUp':
      case '[':
        e.preventDefault(); h.prevPreset(); break;
      case 'ArrowDown':
      case ']':
        e.preventDefault(); h.nextPreset(); break;
      case '/':
        e.preventDefault(); h.focusSearch(); break;
    }
  });
}

/* WIRE IT UP (adapt to your client function names):
 *
 *   installShortcuts({
 *     prevPreset: () => selectPreset(Math.max(1, currentIdx - 1)),
 *     nextPreset: () => selectPreset(Math.min(256, currentIdx + 1)),
 *     focusSearch: () => window.focusPresetSearch && window.focusPresetSearch(),
 *     saveJson: () => document.querySelector('#btnSave')?.click(),
 *     sendToLR: async () => {
 *       if (await uiConfirm('Send the current preset to the device?',
 *                           {okText:'Send'})) sendCurrentPreset();
 *     },
 *   });
 *
 * Optionally surface the list in a "?" help modal so users discover them.
 */
