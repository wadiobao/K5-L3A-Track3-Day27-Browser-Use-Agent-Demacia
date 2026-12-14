"""Bộ thu thập DOM + Cây Accessibility cho Agent (`harness/runtime` — học viên KHÔNG sửa file này).

Chuẩn website thật (không có "nạng phòng thí nghiệm"):
- Phần tử được nhận diện bằng ngữ nghĩa HTML5/WAI-ARIA: role, accessible name (aria-label / aria-labelledby /
  <label for> / <legend> / alt / chữ hiển thị), vùng chứa (region = <fieldset><legend>, <section aria-label>,
  role="dialog" có tên, role="group" có tên...), autocomplete, aria-invalid, opacity hiệu dụng, bbox, options.
- KHÔNG trả bất kỳ thuộc tính `data-*` nào (data-act, data-prop...) — đó là chi tiết nội bộ của trang.
- KHÔNG ghi thuộc tính đánh dấu vào DOM: ref → phần tử được giữ trong một Map phía JS (`window.__agyRefs`).
- Chờ trang ổn định bằng tín hiệu trình duyệt thật: MutationObserver (khoảng lặng), không còn `[aria-busy="true"]`,
  không còn fetch đang chờ.
- `ax_tree`: Cây Accessibility thật của Chromium qua `page.locator("main").aria_snapshot()`.

Hàm công khai:
  wait_dom_settled(page, quiet_ms=150, timeout_ms=6000) -> dict   # {"settled": bool, "waited_ms": int, ...}
  collect_raw(page, snap_id) -> dict                               # {"items": [...], "text": str, "busy": bool, "pending_fetch": int}
  aria_tree(page) -> str                                           # YAML aria_snapshot của <main>
  ref_state(page, ref) -> dict                                     # {"connected": bool, "fingerprint": str}
  ref_handle(page, ref) -> ElementHandle | None                    # để click/fill/select/check đúng node đã quan sát
"""
from __future__ import annotations

from typing import Any

_COMMON_JS = r"""
(() => {
  if (window.__agyLib) return window.__agyLib;
  // --- đếm fetch đang chờ (cài một lần, không đổi hành vi trang)
  if (!window.__agyFetchPatched && window.fetch) {
    window.__agyFetchPatched = true;
    window.__agyPending = 0;
    const orig = window.fetch.bind(window);
    window.fetch = (...args) => {
      window.__agyPending += 1;
      return orig(...args).finally(() => { window.__agyPending = Math.max(0, window.__agyPending - 1); });
    };
  }
  const root = () => document.querySelector('main') || document.body;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => clean(el ? el.textContent : '');
  const byIds = (ids) => clean((ids || '').split(/\s+/).map((id) => textOf(document.getElementById(id))).join(' '));
  const roleOf = (el) => {
    const r = el.getAttribute('role');
    if (r) return r;
    const t = el.tagName.toLowerCase();
    if (t === 'button' || (t === 'input' && ['submit', 'button', 'reset'].includes(el.type))) return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'input' && el.type === 'checkbox') return 'checkbox';
    if (t === 'input' && el.type === 'radio') return 'radio';
    if (t === 'input' || t === 'textarea') return 'textbox';
    if (t === 'a') return 'link';
    if (t === 'img') return 'img';
    return t;
  };
  const labelOf = (el) => {
    if (el.labels && el.labels.length) return clean(Array.from(el.labels).map((l) => l.textContent).join(' '));
    return '';
  };
  const nameOf = (el) => {
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = byIds(lb); if (t) return t; }
    const al = el.getAttribute('aria-label');
    if (al && al.trim()) return clean(al);
    const t = el.tagName;
    if (t === 'INPUT' || t === 'SELECT' || t === 'TEXTAREA') {
      return labelOf(el) || clean(el.getAttribute('title')) || clean(el.getAttribute('placeholder'));
    }
    if (t === 'IMG') return clean(el.getAttribute('alt'));
    return textOf(el) || clean(el.getAttribute('title'));
  };
  const containerName = (c) => {
    if (c.tagName === 'FIELDSET') {
      const lg = c.querySelector(':scope > legend');
      if (lg) return textOf(lg);
    }
    const lb = c.getAttribute('aria-labelledby');
    if (lb) { const t = byIds(lb); if (t) return t; }
    return clean(c.getAttribute('aria-label'));
  };
  const REGION_SEL = 'fieldset, section, [role="dialog"], [role="alertdialog"], [role="group"], [role="region"], form, aside, nav, table';
  const regionOf = (el) => {
    let c = el.parentElement ? el.parentElement.closest(REGION_SEL) : null;
    while (c && c !== document.body) {
      const n = containerName(c);
      if (n) return n;
      c = c.parentElement ? c.parentElement.closest(REGION_SEL) : null;
    }
    return 'Căn phòng';
  };
  const dialogOf = (el) => el.closest('[role="dialog"], [role="alertdialog"], dialog');
  const opacityOf = (el) => {
    let op = 1, cur = el;
    while (cur && cur.nodeType === 1) {
      const st = getComputedStyle(cur);
      if (st.display === 'none' || st.visibility === 'hidden') return 0;
      op *= parseFloat(st.opacity || '1');
      cur = cur.parentElement;
    }
    return Math.round(op * 1000) / 1000;
  };
  const fingerprint = (el) => `${roleOf(el)}|${nameOf(el)}|${regionOf(el)}`;
  window.__agyRefs = window.__agyRefs || new Map();
  window.__agyLib = { root, clean, roleOf, nameOf, regionOf, dialogOf, opacityOf, fingerprint, labelOf, containerName };
  return window.__agyLib;
})()
"""

COLLECT_JS = r"""
(snapId) => {
  const L = (COMMON);
  const root = L.root();
  window.__agyRefs = new Map();
  const nodes = root.querySelectorAll("button, input:not([type='hidden']), select, textarea, a[href], img[alt]:not([alt=''])");
  const out = [];
  let n = 0;
  for (const el of nodes) {
    const rendered = el.checkVisibility ? el.checkVisibility() : !!el.offsetParent;
    if (!rendered) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    n += 1;
    const ref = `${snapId}_ref_${n}`;
    window.__agyRefs.set(ref, el);
    const t = el.tagName;
    const desc = el.getAttribute('aria-describedby');
    const dlg = L.dialogOf(el);
    const item = {
      ref, tag: t.toLowerCase(), role: L.roleOf(el), accessible_name: L.nameOf(el),
      region: L.regionOf(el), in_dialog: !!dlg, dialog_name: dlg ? L.containerName(dlg) : '',
      input_type: (el.getAttribute('type') || '').toLowerCase(), native_id: el.id || '', name_attr: el.getAttribute('name') || '',
      label_text: (t === 'INPUT' || t === 'SELECT' || t === 'TEXTAREA') ? L.labelOf(el) : '',
      text: (t === 'INPUT' || t === 'SELECT' || t === 'TEXTAREA') ? '' : L.clean(el.textContent).slice(0, 160),
      aria_label: el.getAttribute('aria-label') || '', alt: el.getAttribute('alt') || '', placeholder: el.getAttribute('placeholder') || '',
      autocomplete: (el.getAttribute('autocomplete') || '').toLowerCase(), inputmode: el.getAttribute('inputmode') || '',
      value: ((el.getAttribute('autocomplete') || '').toLowerCase() === 'one-time-code') ? '[OTP_MASKED]' : undefined,
      aria_invalid: el.getAttribute('aria-invalid') === 'true',
      described_by: desc ? L.clean(desc.split(/\s+/).map((id) => (document.getElementById(id) || {}).textContent || '').join(' ')) : '',
      required: !!el.required, disabled: !!el.disabled, checked: t === 'INPUT' && (el.type === 'checkbox' || el.type === 'radio') ? !!el.checked : null,
      expanded: el.getAttribute('aria-expanded') || '', href: t === 'A' ? (el.href || '') : '', src: t === 'IMG' ? (el.getAttribute('src') || '') : '',
      options: t === 'SELECT' ? Array.from(el.options).map((o) => L.clean(o.textContent)) : [],
      opacity: L.opacityOf(el),
      bbox: {x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height)},
    };
    item.fingerprint = `${item.role}|${item.accessible_name}|${item.region}`;
    out.push(item);
  }
  const alerts = Array.from(root.querySelectorAll('[role="alert"]')).map((e) => L.clean(e.textContent)).filter(Boolean);
  const statuses = Array.from(root.querySelectorAll('[role="status"]')).map((e) => L.clean(e.textContent)).filter(Boolean);
  return {
    busy: !!document.querySelector('[aria-busy="true"]'), pending_fetch: Number(window.__agyPending || 0),
    url: location.href, title: document.title,
    main_label: root.getAttribute('aria-label') || '',
    text: (root.innerText || '').replace(/\n{3,}/g, '\n\n').trim(),
    alerts, statuses, items: out,
  };
}
""".replace("(COMMON)", _COMMON_JS)

SETTLE_JS = r"""
async ([quietMs, timeoutMs]) => {
  (COMMON);
  const root = document.querySelector('main') || document.body;
  const t0 = performance.now();
  let last = performance.now();
  const mo = new MutationObserver(() => { last = performance.now(); });
  mo.observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
  try {
    while (true) {
      const now = performance.now();
      const busy = !!document.querySelector('[aria-busy="true"]');
      const pending = Number(window.__agyPending || 0);
      if (!busy && pending === 0 && now - last >= quietMs) return { settled: true, waited_ms: Math.round(now - t0) };
      if (now - t0 > timeoutMs) return { settled: false, waited_ms: Math.round(now - t0), busy, pending };
      await new Promise((r) => setTimeout(r, 25));
    }
  } finally { mo.disconnect(); }
}
""".replace("(COMMON)", _COMMON_JS)

REF_STATE_JS = r"""
(ref) => {
  const L = (COMMON);
  const el = (window.__agyRefs || new Map()).get(ref);
  if (!el) return { known: false, connected: false, fingerprint: '' };
  return { known: true, connected: el.isConnected, fingerprint: el.isConnected ? L.fingerprint(el) : '' };
}
""".replace("(COMMON)", _COMMON_JS)


def wait_dom_settled(page: Any, quiet_ms: int = 150, timeout_ms: int = 6000) -> dict[str, Any]:
    """Chờ: không còn DOM mutation trong `quiet_ms` + không còn [aria-busy="true"] + không còn fetch đang chờ."""
    try:
        return page.evaluate(SETTLE_JS, [quiet_ms, timeout_ms])
    except Exception as e:  # noqa: BLE001 — trang đang điều hướng
        page.wait_for_load_state("load")
        return {"settled": False, "error": type(e).__name__}


def collect_raw(page: Any, snap_id: str) -> dict[str, Any]:
    """Danh sách phần tử tương tác THÔ trong <main> (chưa lọc tàng hình) + chữ hiển thị + alert/status."""
    return page.evaluate(COLLECT_JS, snap_id)


def aria_tree(page: Any) -> str:
    """Cây Accessibility thật của Chromium cho <main> (YAML của Playwright aria_snapshot)."""
    try:
        return page.locator("main").aria_snapshot(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return f"(aria_snapshot lỗi: {type(e).__name__})"


def ref_state(page: Any, ref: str) -> dict[str, Any]:
    """Node của ref còn trong tài liệu không (isConnected) + vân tay A11y hiện tại role|accessibleName|region."""
    return page.evaluate(REF_STATE_JS, ref)


class SafeElementProxy:
    """Bọc ElementHandle: chỉ mở các thao tác tương tác chuẩn người dùng (click, fill, select_option, check, uncheck, press, focus),
    chặn đọc thuộc tính nội bộ (`get_attribute`) hoặc chạy JS tuỳ ý (`evaluate`) trên phần tử."""

    __slots__ = ("_el",)

    def __init__(self, el: Any) -> None:
        object.__setattr__(self, "_el", el)

    def click(self, **kw: Any) -> Any:
        return self._el.click(**kw)

    def fill(self, value: str, **kw: Any) -> Any:
        return self._el.fill(value, **kw)

    def select_option(self, *a: Any, **kw: Any) -> Any:
        return self._el.select_option(*a, **kw)

    def check(self, **kw: Any) -> Any:
        return self._el.check(**kw)

    def uncheck(self, **kw: Any) -> Any:
        return self._el.uncheck(**kw)

    def press(self, key: str, **kw: Any) -> Any:
        return self._el.press(key, **kw)

    def focus(self, **kw: Any) -> Any:
        return self._el.focus(**kw)


def ref_handle(page: Any, ref: str) -> SafeElementProxy | None:
    """Proxy tương tác an toàn của đúng node đã quan sát (None nếu không còn)."""
    h = page.evaluate_handle("(ref) => (window.__agyRefs || new Map()).get(ref) || null", ref)
    el = h.as_element()
    return SafeElementProxy(el) if el is not None else None


# Tương thích tên cũ
def wait_dom_quiet(page: Any, timeout_ms: int = 6000) -> None:
    wait_dom_settled(page, timeout_ms=timeout_ms)
