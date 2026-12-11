"""JavaScript BIP runs inside pages: the numbered snapshot, element facts for policy checks, number badges for
screenshots and a cleaned DOM view. Kept apart so the engine reads as Python."""

SNAPSHOT = r"""
([start, limit]) => {
  const INTER = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],' +
    '[role=menuitem],[role=option],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=textbox],' +
    '[role=searchbox],[role=slider],[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
  const roots = [document];
  for (let i = 0; i < roots.length; i++)
    for (const el of roots[i].querySelectorAll('*')) if (el.shadowRoot) roots.push(el.shadowRoot);
  const visible = el => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const inView = el => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim();
  const cssPath = el => { const parts = []; let e = el;
    while (e && e.nodeType === 1 && parts.length < 6) {
      if (e.id && document.querySelectorAll('#' + CSS.escape(e.id)).length === 1) { parts.unshift('#' + CSS.escape(e.id)); break; }
      let i = 1, s = e; while ((s = s.previousElementSibling)) if (s.tagName === e.tagName) i++;
      parts.unshift(e.tagName.toLowerCase() + ':nth-of-type(' + i + ')'); e = e.parentElement; }
    return parts.join(' > '); };
  const nameOf = el => clean(el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') &&
      document.getElementById(el.getAttribute('aria-labelledby'))?.innerText) || (el.labels && el.labels[0]?.innerText) ||
      el.getAttribute('alt') || el.getAttribute('title') || el.innerText || el.getAttribute('placeholder') ||
      el.getAttribute('name') || (el.tagName === 'INPUT' && ['submit','button'].includes(el.type) ? el.value : '') ||
      el.querySelector?.('img[alt]')?.getAttribute('alt') || '').slice(0, 100);
  const roleOf = el => { const r = el.getAttribute('role'); if (r) return r; const t = el.tagName.toLowerCase();
    if (t === 'a') return 'link'; if (t === 'button' || t === 'summary') return 'button'; if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox'; if (el.isContentEditable) return 'textbox';
    if (t === 'input') { const ty = (el.type || 'text').toLowerCase();
      if (['button','submit','reset','image'].includes(ty)) return 'button'; if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio'; if (ty === 'range') return 'slider'; if (ty === 'search') return 'searchbox';
      if (ty === 'file') return 'file'; return 'textbox'; }
    return 'clickable'; };
  // 1. candidates in page order. A label stands in for a checkbox or radio that the site hid and styled.
  const cands = [];
  for (const root of roots) {
    for (let el of root.querySelectorAll(INTER + ',label,h1,h2,h3')) {
      const tag = el.tagName;
      if (tag === 'LABEL') {
        const c = el.control;
        if (!c || visible(c) || !['checkbox','radio'].includes((c.type || '').toLowerCase()) || !visible(el)) continue;
        cands.push({el: c, label: el, heading: false}); continue;
      }
      if (!visible(el)) continue;
      if (/^H[1-3]$/.test(tag)) { if (!el.closest('a,button')) cands.push({el, heading: true}); continue; }
      if (el.parentElement && el.parentElement.closest('a[href],button') && !['INPUT','SELECT','TEXTAREA'].includes(tag)) continue;
      cands.push({el, heading: false});
    }
  }
  // 2. too many? keep what's on screen and nearby (one screen up, two down), in page order
  const total = cands.filter(c => !c.heading).length;
  let keep = cands;
  if (total > limit) {
    const near = c => { const r = (c.label || c.el).getBoundingClientRect(); return r.bottom > -innerHeight && r.top < innerHeight * 3; };
    keep = cands.filter(near);
  }
  const lines = [], info = {}; let n = start;
  for (const c of keep) {
      const el = c.el, tag = el.tagName;
      if (c.heading) { lines.push('#'.repeat(+tag[1]) + ' ' + clean(el.innerText).slice(0, 120)); continue; }
      if (n - start >= limit) break;
      n++;
      (c.label || el).setAttribute('data-argus-ref', String(n));
      const role = roleOf(el), nm = c.label ? clean(c.label.innerText).slice(0, 100) : nameOf(el), form = el.form || el.closest('form');
      const ty = (el.type || '').toLowerCase();
      let line = `[${n}] ${role} "${nm}"`;
      if (role === 'link') { const h = el.getAttribute('href') || ''; if (h && !h.startsWith('javascript')) line += ' -> ' + h.slice(0, 80); }
      if (['INPUT','TEXTAREA','SELECT'].includes(tag) || el.isContentEditable) {
        if (ty === 'password') line += ' (password field)';
        else if (['checkbox','radio'].includes(ty)) line += el.checked ? ' [checked]' : ' [ ]';
        else if (tag === 'SELECT') line += ' value="' + clean(el.selectedOptions[0]?.text) + '" options=' +
          JSON.stringify([...el.options].slice(0, 15).map(o => clean(o.text)));
        else line += ' value="' + clean(el.value ?? el.innerText).slice(0, 60) + '"';
      }
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') line += ' (disabled)';
      if (!inView(c.label || el)) line += ' (scroll to see)';
      lines.push(line);
      info[n] = {role, name: nm, type: ty, tag, password: ty === 'password', css: cssPath(c.label || el),
                 inForm: !!form, formSearch: !!(form && (form.getAttribute('role') === 'search' ||
                   /search/i.test((form.action || '') + ' ' + (form.id || '') + ' ' + (form.className || '')))),
                 search: role === 'searchbox' || /search|query|\bq\b/i.test((el.name || '') + ' ' + (el.id || '') + ' ' + nm)};
  }
  return {lines, info, next: n, total, scroll: [Math.round(scrollY), Math.round(document.documentElement.scrollHeight - innerHeight)]};
}
"""

META = r"""(el) => { if (!el) return null; const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g,' ').trim().slice(0,100);
  const f = el.form || el.closest('form'); const ty = (el.type || '').toLowerCase();
  const role = el.getAttribute('role') || ({A:'link',BUTTON:'button',INPUT:['submit','button'].includes(ty)?'button':'textbox',SELECT:'combobox',TEXTAREA:'textbox'}[el.tagName] || 'clickable');
  return {role, name: t, type: ty, inForm: !!f, password: ty === 'password',
          formSearch: !!(f && (f.getAttribute('role') === 'search' || /search/i.test((f.action||'') + ' ' + (f.id||'')))),
          search: ty === 'search' || /search|query|\bq\b/i.test((el.name||'') + ' ' + (el.id||'') + ' ' + (el.placeholder||''))}; }"""

MARKS_ON = r"""() => { for (const el of document.querySelectorAll('[data-argus-ref]')) { const r = el.getBoundingClientRect();
  if (r.width < 1 || r.bottom < 0 || r.top > innerHeight) continue; const b = document.createElement('div');
  b.className = '__argus_mark'; b.textContent = el.getAttribute('data-argus-ref');
  b.style.cssText = `position:fixed;left:${Math.max(0, r.left)}px;top:${Math.max(0, r.top - 14)}px;z-index:2147483647;` +
    'background:#7c6cff;color:#fff;font:bold 11px/14px sans-serif;padding:0 3px;border-radius:3px;pointer-events:none';
  document.documentElement.appendChild(b); } }"""
MARKS_OFF = "() => document.querySelectorAll('.__argus_mark').forEach(e => e.remove())"

DOM = r"""
(maxChars) => {
  const KEEP = ['href', 'name', 'id', 'type', 'role', 'value', 'placeholder', 'alt', 'title', 'for', 'action', 'method',
                'aria-label', 'aria-expanded', 'aria-checked', 'aria-selected', 'data-argus-ref', 'checked', 'disabled'];
  const root = document.body.cloneNode(true);
  root.querySelectorAll('script,style,noscript,svg,canvas,iframe,template,link,meta').forEach(e => e.remove());
  for (const el of root.querySelectorAll('*')) for (const a of [...el.attributes]) if (!KEEP.includes(a.name)) el.removeAttribute(a.name);
  let html = root.innerHTML.replace(/<!--.*?-->/gs, '').replace(/\s+/g, ' ').replace(/> </g, '><');
  return html.length > maxChars ? html.slice(0, maxChars) + ' …(truncated)' : html;
}
"""
