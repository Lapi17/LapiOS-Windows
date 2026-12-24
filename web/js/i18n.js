/* LapiOS - optional UI languages. English is the source language: it needs no dictionary and costs nothing.
   Other languages load a dictionary and translate the page as it is rendered, including server messages.
   Dictionary keys are the English strings; {} stands for a dynamic value. */
'use strict';

const I18n = {
  KEY: 'lapi.lang',
  lang: 'en',
  exact: new Map(),
  buckets: new Map(),
  cache: new Map(),

  locale() { return this.lang === 'hu' ? 'hu-HU' : 'en-GB'; },

  init() {
    let saved = null;
    try { saved = localStorage.getItem(this.KEY); } catch (e) { /* private mode */ }
    if (saved !== 'hu') return;
    this.lang = 'hu';
    document.documentElement.lang = 'hu';
    fetch(`i18n/hu.json?v=${document.documentElement.dataset.v || ''}`).then(r => r.json()).then(d => this.load(d)).catch(() => {});
  },

  /* Called with the server setting; reloads the page when this browser shows another language */
  apply(lang) {
    const want = lang === 'hu' ? 'hu' : 'en';
    if (want === this.lang) { try { localStorage.setItem(this.KEY, want); } catch (e) { /* private mode */ } return; }
    let stored = null;
    try { localStorage.setItem(this.KEY, want); stored = localStorage.getItem(this.KEY); } catch (e) { /* private mode */ }
    if (stored === want) location.reload();
  },

  load(dict) {
    const words = s => s.toLowerCase().match(/[a-z]{3,}/g) || [];
    Object.keys(dict).forEach(k => {
      if (!k.includes('{}')) { this.exact.set(k, dict[k]); return; }
      const parts = k.split('{}');
      const lit = parts.reduce((a, b) => (b.length > a.length ? b : a), '');
      const w = words(lit)[0];
      if (!w) return;
      const re = new RegExp(`^${parts.map(p => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('(.+?)')}$`);
      const list = this.buckets.get(w) || [];
      list.push({ re, to: dict[k], weight: k.replace(/\{\}/g, '').length });
      this.buckets.set(w, list);
    });
    this.buckets.forEach(l => l.sort((a, b) => b.weight - a.weight));
    this.walk(document.documentElement);
    new MutationObserver(ms => ms.forEach(m => {
      if (m.type === 'characterData') this.text(m.target);
      else if (m.type === 'attributes') this.attr(m.target, m.attributeName);
      else m.addedNodes.forEach(n => this.walk(n));
    })).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['title', 'placeholder'] });
  },

  tr(raw) {
    const t = raw.replace(/\s+/g, ' ').trim();
    if (!/[A-Za-z]/.test(t)) return raw;
    let out = this.cache.get(t);
    if (out === undefined) {
      out = this.exact.get(t);
      if (out === undefined) {
        out = null;
        const seen = new Set();
        for (const w of t.toLowerCase().match(/[a-z]{3,}/g) || []) {
          if (seen.has(w)) continue;
          seen.add(w);
          const hit = (this.buckets.get(w) || []).find(p => p.re.test(t));
          if (hit) {
            const vals = t.match(hit.re).slice(1);
            out = hit.to.replace(/\{\}/g, () => vals.shift());
            break;
          }
        }
      }
      if (this.cache.size > 4000) this.cache.clear();
      this.cache.set(t, out);
    }
    return out === null ? raw : raw.replace(raw.trim(), out);
  },

  skip(el) { return !el || !!el.closest('script,style,textarea,pre,code,.pre,.mono,.fm-list,.xterm,[data-notr]'); },

  text(node) {
    if (this.skip(node.parentElement)) return;
    const n = this.tr(node.data);
    if (n !== node.data) node.data = n;
  },

  attr(el, name) {
    const v = el.getAttribute(name);
    if (!v) return;
    const n = this.tr(v);
    if (n !== v) el.setAttribute(name, n);
  },

  walk(root) {
    if (root.nodeType === 3) { this.text(root); return; }
    if (root.nodeType !== 1) return;
    const it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (it.nextNode()) nodes.push(it.currentNode);
    nodes.forEach(n => this.text(n));
    [root, ...root.querySelectorAll('[title],[placeholder]')].forEach(e => { this.attr(e, 'title'); this.attr(e, 'placeholder'); });
  },
};
I18n.init();
