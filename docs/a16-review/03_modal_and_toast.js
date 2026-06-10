/* Patch 03 — In-page modal + toast to replace native confirm()/alert() (P1)
 *
 * WHY: native confirm()/alert() block the JS event loop and the Socket.IO
 * heartbeat — dangerous during a serial write (Sync All) and impossible to
 * test/theme. This is a zero-dependency drop-in.
 *
 * HOW TO USE:
 *   1. Paste this whole block into the page <script> (once, near the top).
 *   2. Replace call sites:
 *        alert('msg')                 ->  uiToast('msg')
 *        if (confirm('msg')) {...}     ->  uiConfirm('msg').then(ok => { if (ok) {...} })
 *      ...or with async/await:
 *        if (await uiConfirm('msg')) {...}
 *   3. (Optional convenience) keep the old keyword by shadowing it:
 *        window.alert = uiToast;            // fire-and-forget, safe
 *        // NOTE: do NOT shadow window.confirm — it must stay synchronous-looking.
 *        // Migrate confirm() call sites to `await uiConfirm(...)` instead.
 *
 * Styling uses the editor's existing dark palette; tweak the CSS vars below.
 */

(function () {
  if (window.uiConfirm) return; // idempotent

  const css = `
  .ui-modal-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.6);
    display:flex;align-items:center;justify-content:center;z-index:9999;
    font-family:inherit;animation:uiFade .12s ease}
  .ui-modal{background:#1c1c1c;border:1px solid #3a3a3a;border-radius:8px;
    min-width:320px;max-width:440px;box-shadow:0 12px 40px rgba(0,0,0,.5);
    overflow:hidden}
  .ui-modal-body{padding:20px 22px;color:#d8d8d8;font-size:14px;line-height:1.5}
  .ui-modal-title{font-weight:600;color:#fff;margin-bottom:8px;font-size:15px}
  .ui-modal-actions{display:flex;gap:10px;justify-content:flex-end;
    padding:14px 18px;background:#161616;border-top:1px solid #2a2a2a}
  .ui-btn{padding:8px 16px;border-radius:6px;border:1px solid #3a3a3a;
    background:#2a2a2a;color:#ddd;cursor:pointer;font-size:13px;font-family:inherit}
  .ui-btn:hover{background:#333}
  .ui-btn-primary{background:#2563eb;border-color:#2563eb;color:#fff}
  .ui-btn-primary:hover{background:#1d4ed8}
  .ui-btn-danger{background:#b91c1c;border-color:#b91c1c;color:#fff}
  .ui-btn-danger:hover{background:#991b1b}
  .ui-toast-wrap{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);
    z-index:9998;display:flex;flex-direction:column;gap:8px;align-items:center}
  .ui-toast{background:#222;border:1px solid #3a3a3a;color:#eee;
    padding:11px 18px;border-radius:6px;font-size:13px;font-family:inherit;
    box-shadow:0 6px 20px rgba(0,0,0,.4);animation:uiUp .15s ease;max-width:80vw}
  .ui-toast.err{border-color:#b91c1c}
  .ui-toast.ok{border-color:#15803d}
  @keyframes uiFade{from{opacity:0}to{opacity:1}}
  @keyframes uiUp{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
  `;
  const style = document.createElement('style');
  style.textContent = css;
  document.head.appendChild(style);

  let toastWrap;
  function ensureToastWrap() {
    if (!toastWrap) {
      toastWrap = document.createElement('div');
      toastWrap.className = 'ui-toast-wrap';
      document.body.appendChild(toastWrap);
    }
    return toastWrap;
  }

  /** Non-blocking notification. kind: '' | 'ok' | 'err'. */
  window.uiToast = function (msg, kind = '', ms = 3200) {
    const t = document.createElement('div');
    t.className = 'ui-toast' + (kind ? ' ' + kind : '');
    t.textContent = String(msg);
    ensureToastWrap().appendChild(t);
    setTimeout(() => {
      t.style.transition = 'opacity .25s';
      t.style.opacity = '0';
      setTimeout(() => t.remove(), 260);
    }, ms);
  };

  /**
   * Promise-based confirm. Resolves true/false.
   * opts: { title, okText, cancelText, danger:true }
   */
  window.uiConfirm = function (msg, opts = {}) {
    return new Promise((resolve) => {
      const backdrop = document.createElement('div');
      backdrop.className = 'ui-modal-backdrop';
      const danger = !!opts.danger;
      backdrop.innerHTML = `
        <div class="ui-modal" role="dialog" aria-modal="true">
          <div class="ui-modal-body">
            ${opts.title ? `<div class="ui-modal-title"></div>` : ''}
            <div class="ui-modal-msg"></div>
          </div>
          <div class="ui-modal-actions">
            <button class="ui-btn ui-cancel"></button>
            <button class="ui-btn ${danger ? 'ui-btn-danger' : 'ui-btn-primary'} ui-ok"></button>
          </div>
        </div>`;
      // textContent (not innerHTML) to avoid injection from device-supplied names
      if (opts.title) backdrop.querySelector('.ui-modal-title').textContent = opts.title;
      backdrop.querySelector('.ui-modal-msg').textContent = String(msg);
      backdrop.querySelector('.ui-cancel').textContent = opts.cancelText || 'Cancel';
      backdrop.querySelector('.ui-ok').textContent = opts.okText || 'OK';

      function close(val) {
        document.removeEventListener('keydown', onKey);
        backdrop.remove();
        resolve(val);
      }
      function onKey(e) {
        if (e.key === 'Escape') close(false);
        if (e.key === 'Enter') close(true);
      }
      backdrop.querySelector('.ui-ok').addEventListener('click', () => close(true));
      backdrop.querySelector('.ui-cancel').addEventListener('click', () => close(false));
      backdrop.addEventListener('click', (e) => { if (e.target === backdrop) close(false); });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(backdrop);
      backdrop.querySelector('.ui-ok').focus();
    });
  };
})();

/* EXAMPLE migrations (apply at your real call sites):
 *
 *   // Revert button:
 *   onRevertClick = async () => {
 *     if (await uiConfirm('Discard unsaved edits for this preset?',
 *                         {okText:'Discard', danger:true})) {
 *       doRevert();
 *       uiToast('Reverted', 'ok');
 *     }
 *   };
 *
 *   // Sync All (destructive):
 *   if (await uiConfirm('Sync All rewrites EVERY preset on the device from the '
 *        + 'reference dump. Drifted presets will be reverted. Continue?',
 *        {title:'Destructive', okText:'Rewrite all 256', danger:true})) { ... }
 *
 *   // Old alert():
 *   uiToast('Router not found on USB. Click Connect and retry.', 'err');
 */
