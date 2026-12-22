"""Barcode scanner (Honeywell 1900, USB). Windows sees it as a second keyboard: it types the code, then Enter.

The page tells a scan from typing by its speed, so a scan works wherever the cursor is. No driver, no COM port.
Limit of such a scanner: the keys go to the window in front, so the app must be that window.
"""

from __future__ import annotations

SN_MAX_DIGITS = 64  # limit of the AI PC
SN_AREA = "scan-area"  # CSS class: a scan inside this part of the page is a S/N, whatever field has the cursor


def sn_error(sn: str) -> str:
    """'' = can be used. A S/N has digits only (user, 2026-12-22; the AI PC refuses anything else)."""
    if not sn:
        return "Enter the S/N first"
    if not (sn.isascii() and sn.isdigit()):
        return f"S/N must have digits only: {sn[:40]!r}"
    if len(sn) > SN_MAX_DIGITS:
        return f"S/N is longer than {SN_MAX_DIGITS} digits"
    return ""


# Sends the page event "scan" with the code: 4 or more characters, each within 100 ms of the one before, then Enter / Tab.
# (50 ms was too short for the Honeywell 1900 on 2026-12-22.) Without Enter, for a scanner set that way, only when every
# key came within 50 ms: a number typed quickly must not start the machine half finished.
# Every S/N ended with Enter is reported with the time between its keys ("keys"), to see in the log what the scanner does.
# The keys also land in the field with the cursor: S/N box -> the server replaces its text; another field of the
# Run screen (P/N ...) -> its old text comes back; any other field (search, Settings) -> left alone, no scan.
SCAN_JS = """
<script>
(() => {
  const GAP = 100, SURE = 50, WAIT = 150, MIN = 4;
  let code = '', last = 0, slowest = 0, gaps = [], kinds = new Set(), timer = 0, field = null, before = '';
  const editable = el => el && (el.matches('input, textarea') || el.isContentEditable);
  const clear = () => { clearTimeout(timer); code = ''; slowest = 0; field = null; };
  const finish = () => {
    const text = code, el = field, old = before;
    clear();
    if (el && !el.closest('.scan-sn')) {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      set.call(el, old);
      el.dispatchEvent(new Event('input', {bubbles: true}));
    }
    emitEvent('scan', text);
  };
  window.addEventListener('keydown', e => {
    if (['Shift', 'CapsLock', 'NumLock'].includes(e.key)) return;
    const gap = Math.round(e.timeStamp - last), fast = gap <= GAP;
    const el = document.activeElement;
    if (e.key === 'Enter' || e.key === 'Tab') {
      const scan = fast && code.length >= MIN;
      if (gaps.length >= MIN && (scan || (el && el.closest('.scan-sn'))))
        emitEvent('keys', {scan, gaps: gaps.slice(1), enter: gap, kinds: [...kinds].join(' ')});
      gaps = []; kinds.clear();
      if (scan) {   // not a click on the button that has the focus
        e.preventDefault(); e.stopImmediatePropagation(); finish();
      } else clear();
      last = e.timeStamp;
      return;
    }
    if (gap > 2000) { gaps = []; kinds.clear(); }
    gaps.push(gap); if (gaps.length > 64) gaps.shift();
    kinds.add((e.altKey ? 'Alt+' : '') + (e.key === 'Process' ? 'IME' : (e.code || '?').replace(/[0-9A-Z]$/, '')));
    last = e.timeStamp;
    // an active Chinese input method hides the key, the digit is still in e.code
    const digit = /^(?:Digit|Numpad)([0-9])$/.exec(e.code || '');
    const key = e.key.length === 1 ? e.key : (e.key === 'Process' && digit ? digit[1] : '');
    if (!key || e.repeat || e.ctrlKey || e.altKey || e.metaKey
        || (editable(el) && !el.closest('.scan-area'))) { clear(); return; }
    if (!fast || !code) { clear(); field = editable(el) ? el : null; before = field ? field.value : ''; }
    else slowest = Math.max(slowest, gap);
    code += key;
    clearTimeout(timer);
    if (code.length >= MIN && slowest <= SURE) timer = setTimeout(finish, WAIT);
  }, true);
})();
</script>
"""
