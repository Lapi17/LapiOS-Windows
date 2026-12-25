/* LapiOS – shared utilities, icons, API, modal windows, notifications, background jobs */
'use strict';

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));

/* ---------------------------------------------------------------- ikonok */
const ICONS = {
  home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/>',
  box: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
  folder: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
  folderPlus: '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/><path d="M12 10v6M9 13h6"/>',
  file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
  filePlus: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M12 12v6M9 15h6"/>',
  fileText: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8M16 17H8M10 9H8"/>',
  activity: '<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  monitor: '<rect width="20" height="14" x="2" y="3" rx="2"/><path d="M8 21h8M12 17v4"/>',
  hdd: '<line x1="22" x2="2" y1="12" y2="12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/><line x1="6" x2="6.01" y1="16" y2="16"/><line x1="10" x2="10.01" y1="16" y2="16"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
  server: '<rect width="20" height="8" x="2" y="2" rx="2"/><rect width="20" height="8" x="2" y="14" rx="2"/><line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>',
  terminal: '<polyline points="4 17 10 11 4 5"/><line x1="12" x2="20" y1="19" y2="19"/>',
  sliders: '<line x1="4" x2="4" y1="21" y2="14"/><line x1="4" x2="4" y1="10" y2="3"/><line x1="12" x2="12" y1="21" y2="12"/><line x1="12" x2="12" y1="8" y2="3"/><line x1="20" x2="20" y1="21" y2="16"/><line x1="20" x2="20" y1="12" y2="3"/><line x1="2" x2="6" y1="14" y2="14"/><line x1="10" x2="14" y1="8" y2="8"/><line x1="18" x2="22" y1="16" y2="16"/>',
  cog: '<circle cx="12" cy="12" r="3"/><path d="M12 1v3M12 20v3M4.22 4.22l2.12 2.12M17.66 17.66l2.12 2.12M1 12h3M20 12h3M4.22 19.78l2.12-2.12M17.66 6.34l2.12-2.12"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" x2="9" y1="12" y2="12"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  stop: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
  pause: '<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
  check: '<polyline points="20 6 9 17 4 12"/>',
  search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
  chevR: '<path d="m9 18 6-6-6-6"/>',
  chevL: '<path d="m15 18-6-6 6-6"/>',
  chevU: '<path d="m18 15-6-6-6 6"/>',
  chevD: '<path d="m6 9 6 6 6-6"/>',
  arrowUp: '<path d="m5 12 7-7 7 7"/><path d="M12 19V5"/>',
  arrowDown: '<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>',
  arrowL: '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
  arrowR: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  dots: '<circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/>',
  external: '<path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  copy: '<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/>',
  scissors: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><line x1="20" x2="8.12" y1="4" y2="15.88"/><line x1="14.47" x2="20" y1="14.48" y2="20"/><line x1="8.12" x2="12" y1="8.12" y2="12"/>',
  clipboard: '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
  archive: '<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/>',
  eye: '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  power: '<path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.77.04"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
  memory: '<path d="M6 19v-3M10 19v-3M14 19v-3M18 19v-3M8 11V9M16 11V9M12 11V9M2 15h20M2 7a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v1.1a2 2 0 0 0 0 3.84V17a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-5.06a2 2 0 0 0 0-3.84Z"/>',
  thermo: '<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  star: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
  list: '<line x1="8" x2="21" y1="6" y2="6"/><line x1="8" x2="21" y1="12" y2="12"/><line x1="8" x2="21" y1="18" y2="18"/><line x1="3" x2="3.01" y1="6" y2="6"/><line x1="3" x2="3.01" y1="12" y2="12"/><line x1="3" x2="3.01" y1="18" y2="18"/>',
  bag: '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/><path d="M3 6h18"/><path d="M16 10a4 4 0 0 1-8 0"/>',
  zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"/>',
  image: '<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>',
  film: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M7 3v18M3 7.5h4M3 12h18M3 16.5h4M17 3v18M17 7.5h4M17 16.5h4"/>',
  music: '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
  code: '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>',
  user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  lock: '<rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
  alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4M12 17h.01"/>',
  menu: '<line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="18" y2="18"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  layers: '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
  share: '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" x2="15.42" y1="13.51" y2="17.49"/><line x1="15.41" x2="8.59" y1="6.51" y2="10.49"/>',
  wifi: '<path d="M5 13a10 10 0 0 1 14 0"/><path d="M8.5 16.5a5 5 0 0 1 7 0"/><path d="M2 8.82a15 15 0 0 1 20 0"/><line x1="12" x2="12.01" y1="20" y2="20"/>',
  gauge: '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
  sparkles: '<path d="M12 3l1.9 5.8L20 10l-6.1 1.2L12 17l-1.9-5.8L4 10l6.1-1.2Z"/><path d="M19 17v4M17 19h4"/>',
  calendar: '<rect width="18" height="18" x="3" y="4" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  palette: '<circle cx="13.5" cy="6.5" r="1"/><circle cx="17.5" cy="10.5" r="1"/><circle cx="8.5" cy="7.5" r="1"/><circle cx="6.5" cy="12.5" r="1"/><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.93 0 1.65-.75 1.65-1.69 0-.44-.18-.84-.44-1.13-.29-.29-.44-.65-.44-1.12a1.64 1.64 0 0 1 1.67-1.67h2c3.05 0 5.55-2.5 5.55-5.55C21.97 6.01 17.46 2 12 2z"/>',
  key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>',
  rocket: '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/><path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/>',
  usb: '<circle cx="10" cy="7" r="1"/><circle cx="4" cy="20" r="1"/><path d="M4.7 19.3 19 5M21 3l-3 1 2 2ZM9.26 7.68 5 12l2 5M10 14l5 2 3.5-3.5M18 12l1-1 1 1-1 1Z"/>',
  ping: '<path d="M2 12h4l3-9 6 18 3-9h4"/>',
  history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  undo: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
  users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  pie: '<path d="M21.21 15.89A10 10 0 1 1 8 2.83"/><path d="M22 12A10 10 0 0 0 12 2v10z"/>',
  save: '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/><polyline points="7 3 7 8 15 8"/>',
  wall: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18M3 15h18M9 3v6M15 9v6M9 15v6"/>',
  qr: '<rect width="5" height="5" x="3" y="3" rx="1"/><rect width="5" height="5" x="16" y="3" rx="1"/><rect width="5" height="5" x="3" y="16" rx="1"/><path d="M21 16h-3a2 2 0 0 0-2 2v3M21 21v.01M12 7v3a2 2 0 0 1-2 2H7M3 12h.01M12 3h.01M12 16v.01M16 12h1M21 12v.01M12 21v-1"/>',
  stethoscope: '<path d="M4.8 2.3A.3.3 0 1 0 5 2H4a2 2 0 0 0-2 2v5a6 6 0 0 0 6 6 6 6 0 0 0 6-6V4a2 2 0 0 0-2-2h-1a.2.2 0 1 0 .3.3"/><path d="M8 15v1a6 6 0 0 0 6 6 6 6 0 0 0 6-6v-4"/><circle cx="20" cy="10" r="2"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  nova: '<path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/><circle cx="12" cy="12" r="3"/>',
};

const isAdmin = () => !!(State.me && State.me.role === 'admin');

function icon(name, cls = '') {
  return `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ICONS.info}</svg>`;
}

/* formatting */
function esc(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

const fmt = {
  bytes(n, d = 1) {
    n = Number(n) || 0;
    if (n < 1024) return `${Math.round(n)} B`;
    const u = ['KB', 'MB', 'GB', 'TB', 'PB'];
    let i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
    return `${n.toFixed(n >= 100 ? 0 : d)} ${u[i]}`;
  },
  rate(n) { return `${fmt.bytes(n)}/s`; },
  bits(n) {
    n = (Number(n) || 0) * 8;
    const u = ['bit/s', 'Kbit/s', 'Mbit/s', 'Gbit/s'];
    let i = 0;
    while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
    return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}`;
  },
  pct(n, d = 0) { return n == null ? '–' : `${Number(n).toFixed(d)}%`; },
  dur(s) {
    s = Math.max(0, Math.floor(s || 0));
    const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
    if (d) return `${d} days ${h} hours`;
    if (h) return `${h} hours ${m} minutes`;
    if (m) return `${m} min`;
    return `${s} mp`;
  },
  date(ts) {
    if (!ts) return '–';
    const d = new Date(typeof ts === 'number' ? ts * 1000 : ts);
    if (isNaN(d)) return '–';
    return d.toLocaleString(I18n.locale(), { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
  },
  time(ts) { return new Date(ts * 1000).toLocaleTimeString(I18n.locale(), { hour: '2-digit', minute: '2-digit' }); },
  ago(ts) {
    const s = Date.now() / 1000 - ts;
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.floor(s / 60)} perce`;
    if (s < 86400) return `${Math.floor(s / 3600)} hours ago`;
    return `${Math.floor(s / 86400)} napja`;
  },
};

function levelOf(pct, warn = 75, err = 90) { return pct >= err ? 'err' : pct >= warn ? 'warn' : ''; }
function barHtml(pct, cls = '') {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  return `<div class="bar ${cls} ${levelOf(p)}"><i style="width:${p}%"></i></div>`;
}
/* Rewrite the DOM only if the content has actually changed (saves the browser during live updates). */
function setHtml(el, html) {
  if (el && el.__html !== html) { el.innerHTML = html; el.__html = html; }
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
function h(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }

/* ---------------------------------------------------------------- API */
class ApiError extends Error {
  constructor(msg, status) { super(msg); this.status = status; }
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: { 'X-Lapi': '1' }, credentials: 'same-origin' };
  if (opts.body !== undefined) {
    if (opts.body instanceof Blob || opts.body instanceof ArrayBuffer) {
      init.body = opts.body;
      if (opts.contentType) init.headers['Content-Type'] = opts.contentType;
    } else {
      init.body = JSON.stringify(opts.body);
      init.headers['Content-Type'] = 'application/json';
    }
  }
  if (opts.signal) init.signal = opts.signal;
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new ApiError('The server is unreachable.', 0);
  }
  let data = {};
  const text = await res.text();
  try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text.slice(0, 300) }; }
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    if (window.App) App.sessionExpired();
    throw new ApiError('Session expired, please log in again.', 401);
  }
  if (res.status === 428 && !opts.retried) {
    // critical operation: password-protected confirmation, then the same request again, once more
    if (await Reauth.ask()) return api(path, Object.assign({}, opts, { retried: true }));
    throw new ApiError('The operation cannot be completed without confirmation.', 428);
  }
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map(d => d.msg || JSON.stringify(d)).join('\n');
    throw new ApiError(msg || `Error (${res.status})`, res.status);
  }
  return data;
}
/* Password confirmation required for critical operations (valid for 15 minutes). Only one window at a time. */
const Reauth = {
  pending: null,
  ask() {
    if (Reauth.pending) return Reauth.pending;
    const totp = !!(State.me && State.me.totp);
    const body = h(`<div><div class="muted small" style="margin-bottom:14px">This is a system-level operation. For security reasons, please re-enter your password – you will not be asked again for 15 minutes.</div>
      <div class="field"><label>Password</label><input class="input" type="password" autocomplete="current-password" data-pw></div>
      ${totp ? '<div class="field"><label>Two-Factor Authentication (2FA)</label><input class="input mono" inputmode="numeric" maxlength="7" autocomplete="one-time-code" data-code></div>' : ''}</div>`);
    const submit = async () => {
      const code = $('[data-code]', body);
      await POST('/api/auth/elevate', { password: $('[data-pw]', body).value, code: code ? code.value.trim() : undefined });
      if (State.me) State.me.elevated = true;
      return true;
    };
    Reauth.pending = Modal.open({
      title: 'Confirmation', icon: 'lock', body,
      onOpen: m => body.addEventListener('keydown', async e => {
        if (e.key !== 'Enter') return;
        e.preventDefault();
        try { if (await submit()) m.close(true); } catch (err) { toastErr(err); }
      }),
      buttons: [{ label: 'Cancel', value: false }, { label: 'Confirmation', cls: 'primary', action: submit }],
    }).then(v => { Reauth.pending = null; return !!v; });
    return Reauth.pending;
  },
  /* websocket (terminal) before: it is not possible to resend the request there, so we check in advance */
  async ensure() {
    try { const me = await GET('/api/auth/me'); if (me.elevated) return true; } catch (e) { return false; }
    return Reauth.ask();
  },
};

const GET = p => api(p);
const POST = (p, body = {}) => api(p, { method: 'POST', body });
const PUT = (p, body = {}) => api(p, { method: 'PUT', body });
function qs(obj) {
  const p = new URLSearchParams();
  Object.entries(obj).forEach(([k, v]) => {
    if (Array.isArray(v)) v.forEach(x => p.append(k, x));
    else if (v !== undefined && v !== null) p.append(k, v);
  });
  return p.toString();
}

/* notifications */
function toast(msg, type = 'ok', ms = 3800) {
  const ic = { ok: 'check', err: 'alert', warn: 'alert', info: 'info' }[type] || 'info';
  const el = h(`<div class="toast ${type}">${icon(ic)}<div>${esc(msg)}</div></div>`);
  $('#toasts').appendChild(el);
  const close = () => { el.classList.add('out'); setTimeout(() => el.remove(), 260); };
  el.onclick = close;
  setTimeout(close, type === 'err' ? Math.max(ms, 6500) : ms);
}
function toastErr(e) { if (e && e.name === 'AbortError') return; toast(e && e.message ? e.message : String(e), 'err'); }

/* ---------------------------------------------------------------- modal windows */
const Modal = {
  stack: [],
  open({ title = '', body = '', icon: ic = '', size = '', buttons = [], onOpen, onClose, dismissable = true } = {}) {
    return new Promise(resolve => {
      const bg = h(`<div class="modal-bg"><div class="modal ${size}">
        <div class="modal-h"><h3>${ic ? icon(ic) : ''}<span>${esc(title)}</span></h3><button class="btn ghost icon sm" data-x>${icon('x')}</button></div>
        <div class="modal-b"></div>${buttons.length ? '<div class="modal-f"></div>' : ''}</div></div>`);
      const m = { el: bg, body: $('.modal-b', bg), resolved: false };
      if (typeof body === 'string') m.body.innerHTML = body; else if (body) m.body.appendChild(body);
      m.close = (val) => {
        if (m.resolved) return;
        m.resolved = true;
        bg.remove();
        Modal.stack = Modal.stack.filter(x => x !== m);
        if (onClose) onClose(val);
        resolve(val);
      };
      m.setTitle = t => { $('.modal-h span', bg).textContent = t; };
      const foot = $('.modal-f', bg);
      buttons.filter(Boolean).forEach(b => {
        const btn = h(`<button class="btn ${b.cls || ''} ${b.left ? 'left' : ''}">${b.icon ? icon(b.icon) : ''}${esc(b.label)}</button>`);
        btn.onclick = async () => {
          if (!b.action) return m.close(b.value);
          btn.classList.add('loading');
          try {
            const r = await b.action(m, btn);
            if (r !== false && !m.resolved) m.close(r === undefined ? b.value : r);
          } catch (e) { toastErr(e); } finally { btn.classList.remove('loading'); }
        };
        foot.appendChild(btn);
      });
      $('[data-x]', bg).onclick = () => m.close(undefined);
      if (dismissable) bg.addEventListener('mousedown', e => { if (e.target === bg) m.close(undefined); });
      $('#modals').appendChild(bg);
      Modal.stack.push(m);
      m.dismissable = dismissable;
      if (onOpen) onOpen(m);
      const first = $('input:not([type=checkbox]):not([type=hidden]), textarea, select', m.body);
      if (first && !first.readOnly) setTimeout(() => first.focus(), 30);
    });
  },
  top() { return Modal.stack[Modal.stack.length - 1]; },
};

function confirmDlg(title, text, { danger = false, ok = 'OK', html = false } = {}) {
  return Modal.open({
    title, icon: danger ? 'alert' : 'info',
    body: html ? text : `<p style="margin:0;white-space:pre-line">${esc(text)}</p>`,
    buttons: [{ label: 'Cancel', value: false }, { label: ok, cls: danger ? 'danger' : 'primary', value: true }],
  }).then(v => !!v);
}

function promptDlg(title, label, value = '', { placeholder = '', ok = 'Save', type = 'text' } = {}) {
  const body = h(`<div><div class="field"><label>${esc(label)}</label><input class="input" type="${type}" placeholder="${esc(placeholder)}"></div></div>`);
  const inp = $('input', body);
  inp.value = value;
  return Modal.open({
    title, body,
    onOpen: m => {
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); m.close(inp.value); } });
      setTimeout(() => {
        inp.focus();
        const dot = value.lastIndexOf('.');
        inp.setSelectionRange(0, dot > 0 ? dot : value.length);
      }, 40);
    },
    buttons: [{ label: 'Cancel', value: null }, { label: ok, cls: 'primary', action: () => inp.value }],
  }).then(v => (v === undefined ? null : v));
}

function formDlg(title, fields, { ok = 'Save', icon: ic = '', intro = '' } = {}) {
  const body = h('<div></div>');
  if (intro) body.appendChild(h(`<div class="muted small" style="margin-bottom:14px">${intro}</div>`));
  fields.forEach(f => {
    let ctrl;
    if (f.type === 'select') {
      ctrl = `<select class="input" name="${f.name}">${f.options.map(o => `<option value="${esc(o.value)}">${esc(o.label)}</option>`).join('')}</select>`;
    } else if (f.type === 'checkbox') {
      body.appendChild(h(`<div class="field"><label class="check"><input type="checkbox" name="${f.name}" ${f.value ? 'checked' : ''}> ${esc(f.label)}</label>${f.hint ? `<div class="hint">${f.hint}</div>` : ''}</div>`));
      return;
    } else if (f.type === 'textarea') {
      ctrl = `<textarea class="input mono" rows="${f.rows || 6}" name="${f.name}" placeholder="${esc(f.placeholder || '')}"></textarea>`;
    } else {
      ctrl = `<input class="input" type="${f.type || 'text'}" name="${f.name}" placeholder="${esc(f.placeholder || '')}" autocomplete="off">`;
    }
    const el = h(`<div class="field"><label>${esc(f.label)}</label>${ctrl}${f.hint ? `<div class="hint">${f.hint}</div>` : ''}</div>`);
    const c = $('[name]', el);
    if (f.value !== undefined && f.value !== null) c.value = f.value;
    body.appendChild(el);
  });
  const collect = () => {
    const out = {};
    $$('[name]', body).forEach(c => { out[c.name] = c.type === 'checkbox' ? c.checked : c.value; });
    return out;
  };
  return Modal.open({
    title, body, icon: ic,
    onOpen: m => body.addEventListener('keydown', e => {
      if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); m.close(collect()); }
    }),
    buttons: [{ label: 'Cancel', value: null }, { label: ok, cls: 'primary', action: () => collect() }],
  }).then(v => v || null);
}

/* ---------------------------------------------------------------- local menu */
const Ctx = {
  el: null,
  open(x, y, items) {
    Ctx.close();
    const menu = h('<div class="ctx-menu"></div>');
    items.filter(Boolean).forEach(it => {
      if (it === '-') { menu.appendChild(h('<hr>')); return; }
      const b = h(`<button class="${it.danger ? 'danger' : ''}">${icon(it.icon || 'chevR', 'sm')}${esc(it.label)}</button>`);
      b.onclick = () => { Ctx.close(); it.action(); };
      menu.appendChild(b);
    });
    document.body.appendChild(menu);
    const r = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(6, Math.min(x, innerWidth - r.width - 8))}px`;
    menu.style.top = `${Math.max(6, Math.min(y, innerHeight - r.height - 8))}px`;
    Ctx.el = menu;
  },
  fromButton(btn, items) {
    const r = btn.getBoundingClientRect();
    Ctx.open(r.right - 200, r.bottom + 4, items);
  },
  close() { if (Ctx.el) { Ctx.el.remove(); Ctx.el = null; } },
};
document.addEventListener('mousedown', e => { if (Ctx.el && !Ctx.el.contains(e.target)) Ctx.close(); });
window.addEventListener('blur', () => Ctx.close());
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape') return;
  if (Ctx.el) { Ctx.close(); return; }
  const top = Modal.top();
  if (top && top.dismissable) top.close(undefined);
});

/* ---------------------------------------------------------------- application icons */
const ICON_CDN = 'https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/';
const LETTER_COLORS = ['#7c5cff', '#06b6d4', '#ec4899', '#f59e0b', '#10b981', '#3b82f6', '#ef4444', '#8b5cf6', '#14b8a6'];
function appIcon(iconName, title, cls = '') {
  const letter = esc((title || '?').trim().charAt(0).toUpperCase() || '?');
  let hash = 0;
  for (const ch of String(title || '')) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const color = LETTER_COLORS[hash % LETTER_COLORS.length];
  const fallback = `<div class="app-icon letter ${cls}" style="background:linear-gradient(135deg,${color},${color}99)">${letter}</div>`;
  if (!iconName) return fallback;
  let src = iconName;
  if (/^upload:[a-f0-9]{16}$/.test(src)) src = '/api/icons/' + src.slice(7);  /* own uploaded icon */
  else if (!/^https?:\/\//.test(src)) src = ICON_CDN + encodeURIComponent(String(iconName).toLowerCase()) + '.png';
  return `<img class="app-icon ${cls}" src="${esc(src)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-fb="${esc(fallback)}">`;
}
/* icon cannot be loaded instead of a letter icon (inline without onerror, due to strict CSP) */
document.addEventListener('error', e => {
  const t = e.target;
  if (t && t.tagName === 'IMG' && t.dataset && t.dataset.fb) t.outerHTML = t.dataset.fb;
}, true);
function appUrl(t) {
  if (!t.port) return null;
  const scheme = t.scheme || 'http';
  const def = (scheme === 'http' && +t.port === 80) || (scheme === 'https' && +t.port === 443);
  return `${scheme}://${location.hostname}${def ? '' : ':' + t.port}${t.path || '/'}`;
}

/* background tasks */
const Jobs = {
  list: [],
  watchers: {},
  timer: null,
  async poll() {
    try {
      const r = await GET('/api/jobs');
      Jobs.list = r.jobs;
      Jobs.render();
      for (const j of r.jobs) {
        const w = Jobs.watchers[j.id];
        if (w && j.status !== 'running') {
          delete Jobs.watchers[j.id];
          w.forEach(fn => { try { fn(j); } catch (e) { console.error(e); } });
        }
      }
    } catch (e) { /* csendben */ }
    const running = Jobs.list.some(j => j.status === 'running') || Object.keys(Jobs.watchers).length;
    clearTimeout(Jobs.timer);
    Jobs.timer = setTimeout(Jobs.poll, running ? 1500 : 15000);
  },
  render() {
    const btn = $('#jobs-btn');
    if (!btn) return;
    const running = Jobs.list.filter(j => j.status === 'running').length;
    btn.classList.toggle('busy', running > 0);
    btn.innerHTML = icon(running ? 'refresh' : 'list') + (running ? `<span class="count">${running}</span>` : '');
  },
  onDone(id, fn) {
    (Jobs.watchers[id] = Jobs.watchers[id] || []).push(fn);
    clearTimeout(Jobs.timer);
    Jobs.timer = setTimeout(Jobs.poll, 800);
  },
  /* Job tracking: live log in a modal window. Returns to the final state. */
  show(id, title) {
    let since = 0, stop = false;
    const body = h(`<div class="col">
      <div class="row"><span class="badge info" data-st>Running…</span><div class="grow bar" data-bar hidden><i style="width:0"></i></div></div>
      <pre class="pre" style="min-height:220px;max-height:55vh" data-log></pre></div>`);
    const log = $('[data-log]', body), st = $('[data-st]', body), bar = $('[data-bar]', body);
    return new Promise(resolve => {
      let final = null;
      Modal.open({
        title: title || 'Job', icon: 'terminal', size: 'wide', body,
        buttons: [{ label: 'Closing (background process continues)', value: null }],
        onClose: () => { stop = true; resolve(final); },
        onOpen: async (m) => {
          while (!stop) {
            try {
              const j = await GET(`/api/jobs/${id}?since=${since}`);
              m.setTitle(j.title);
              if (j.lines.length) {
                const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 30;
                log.textContent += j.lines.join('\n') + '\n';
                if (atBottom) log.scrollTop = log.scrollHeight;
              }
              since = j.next;
              if (j.progress != null) { bar.hidden = false; $('i', bar).style.width = `${Math.round(j.progress * 100)}%`; }
              if (j.status !== 'running') {
                final = j;
                st.className = `badge ${j.status === 'done' ? 'ok' : 'err'}`;
                st.textContent = j.status === 'done' ? 'Done' : 'Error';
                const fb = $('.modal-f .btn', m.el);
                if (fb) { fb.textContent = 'Close'; fb.classList.add('primary'); }
                Jobs.poll();
                break;
              }
            } catch (e) { if (e.status === 404) break; }
            await new Promise(r => setTimeout(r, 900));
          }
        },
      });
    });
  },
  /* After job start: show log, then callback at the end */
  async run(promise, title, { silent = false } = {}) {
    const r = await promise;
    if (!r || !r.job) return r;
    Jobs.poll();
    if (silent) {
      return new Promise(resolve => Jobs.onDone(r.job, j => {
        if (j.status === 'done') toast(`${j.title}: done`); else toast(`${j.title}: ${j.error || 'error'}`, 'err');
        resolve(j);
      }));
    }
    const j = await Jobs.show(r.job, title);
    if (j) return j;
    return new Promise(resolve => Jobs.onDone(r.job, jj => {
      if (jj.status === 'done') toast(`${jj.title}: done`); else toast(`${jj.title}: ${jj.error || 'error'}`, 'err');
      resolve(jj);
    }));
  },
  popover(btn) {
    const old = $('.pop');
    if (old) { old.remove(); return; }
    const r = btn.getBoundingClientRect();
    const pop = h('<div class="pop"></div>');
    if (!Jobs.list.length) pop.innerHTML = '<div class="empty small" style="padding:26px">No background jobs.</div>';
    Jobs.list.slice(0, 30).forEach(j => {
      const cls = j.status === 'running' ? 'info' : j.status === 'done' ? 'ok' : 'err';
      const lbl = j.status === 'running' ? 'Running' : j.status === 'done' ? 'Done' : 'Error';
      const it = h(`<div class="job-item"><div class="row"><b class="grow ellipsis">${esc(j.title)}</b><span class="badge ${cls}">${lbl}</span></div>
        ${j.progress != null && j.status === 'running' ? barHtml(j.progress * 100, 'thin') : ''}
        <div class="tiny muted">${fmt.date(j.started)}${j.error ? ' · ' + esc(j.error) : ''}</div></div>`);
      it.onclick = () => { pop.remove(); Jobs.show(j.id, j.title); };
      pop.appendChild(it);
    });
    document.body.appendChild(pop);
    pop.style.top = `${r.bottom + 6}px`;
    pop.style.left = `${Math.max(8, Math.min(r.right - pop.offsetWidth, innerWidth - pop.offsetWidth - 8))}px`;
    setTimeout(() => {
      const off = e => { if (!pop.contains(e.target) && e.target !== btn) { pop.remove(); document.removeEventListener('mousedown', off); } };
      document.addEventListener('mousedown', off);
    });
  },
};

/* ring gauge */
function gaugeHtml(id, color) {
  const c = 2 * Math.PI * 36;
  return `<div class="gauge" id="${id}"><svg viewBox="0 0 84 84"><circle class="track" cx="42" cy="42" r="36"/>
    <circle class="val" cx="42" cy="42" r="36" stroke="${color || 'var(--accent)'}" stroke-dasharray="${c}" stroke-dashoffset="${c}"/></svg>
    <div class="lbl">–</div></div>`;
}
function setGauge(el, pct, label, color) {
  if (!el) return;
  const c = 2 * Math.PI * 36;
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const v = $('.val', el);
  v.style.strokeDashoffset = c * (1 - p / 100);
  v.setAttribute('stroke', p >= 90 ? 'var(--err)' : p >= 75 ? 'var(--warn)' : (color || 'var(--accent)'));
  $('.lbl', el).textContent = label != null ? label : `${Math.round(p)}%`;
}

/* Page listing */
const Pages = {};
const State = { settings: null, user: null, info: null, me: null, platform: 'linux' };
const isWindows = () => State.platform === 'windows';

/* notification center (event log) */
const Events = {
  list: [],
  timer: null,
  seen() { try { return +localStorage.getItem('lapi-ev-seen') || 0; } catch (e) { return 0; } },
  async poll() {
    clearTimeout(Events.timer);
    if (!isAdmin()) return;
    try { Events.list = (await GET('/api/events?limit=60')).events; Events.render(); } catch (e) { /* csendben */ }
    Events.timer = setTimeout(Events.poll, 60000);
  },
  render() {
    const btn = $('#events-btn');
    if (!btn) return;
    btn.hidden = !isAdmin();
    const unread = Events.list.filter(e => e.id > Events.seen() && e.level !== 'info').length;
    btn.innerHTML = icon('bell') + (unread ? `<span class="count">${unread > 9 ? '9+' : unread}</span>` : '');
  },
  popover(btn) {
    const old = $('.pop');
    if (old) { old.remove(); return; }
    const r = btn.getBoundingClientRect();
    const lvl = { ok: ['ok', 'check'], info: ['info', 'info'], warn: ['warn', 'alert'], err: ['err', 'alert'] };
    const pop = h(`<div class="pop"><div class="row between" style="padding:8px 10px 4px"><b>Notifications</b>
      <button class="btn ghost sm" data-clear>${icon('trash', 'sm')} Delete</button></div></div>`);
    if (!Events.list.length) pop.appendChild(h('<div class="empty small" style="padding:26px">No events.</div>'));
    Events.list.forEach(e => {
      const [cls, ic] = lvl[e.level] || lvl.info;
      pop.appendChild(h(`<div class="job-item" style="cursor:default"><div class="row" style="align-items:flex-start">
        <span class="${cls}-t" style="margin-top:1px">${icon(ic, 'sm')}</span><div class="grow" style="min-width:0">
        <b class="small" style="display:block">${esc(e.title)}</b>${e.message ? `<div class="tiny muted" style="white-space:pre-line;overflow-wrap:anywhere">${esc(e.message)}</div>` : ''}
        <div class="tiny muted">${fmt.date(e.t)}${e.id > Events.seen() ? ' · <span class="badge accent" style="padding:0 6px">new</span>' : ''}</div></div></div></div>`));
    });
    $('[data-clear]', pop).onclick = async () => {
      if (!await confirmDlg('Event deletion', 'All events will be deleted from the log.', { ok: 'Delete' })) return;
      try { await POST('/api/events/clear'); Events.list = []; pop.remove(); Events.render(); } catch (err) { toastErr(err); }
    };
    document.body.appendChild(pop);
    pop.style.top = `${r.bottom + 6}px`;
    pop.style.left = `${Math.max(8, Math.min(r.right - pop.offsetWidth, innerWidth - pop.offsetWidth - 8))}px`;
    if (Events.list.length) { try { localStorage.setItem('lapi-ev-seen', String(Events.list[0].id)); } catch (e) { /* */ } }
    Events.render();
    setTimeout(() => {
      const off = ev => { if (!pop.contains(ev.target) && !btn.contains(ev.target)) { pop.remove(); document.removeEventListener('mousedown', off); } };
      document.addEventListener('mousedown', off);
    });
  },
};

/* QR code generator loading on demand (for 2FA setup) */
let qrPromise = null;
function loadQr() {
  if (window.qrcode) return Promise.resolve();
  if (!qrPromise) {
    qrPromise = loadScript('vendor/qrcode.js')
      .catch(() => loadScript('https://cdn.jsdelivr.net/npm/qrcode-generator@1.4.4/qrcode.js', SRI.qrcode))
      .catch(e => { qrPromise = null; throw e; });
  }
  return qrPromise;
}
async function qrSvg(text) {
  await loadQr();
  const q = window.qrcode(0, 'M');
  q.addData(text);
  q.make();
  return q.createSvgTag(5, 3);
}

/* CDN backup files have a fixed content: if the CDN sends something else, the browser won't execute it */
const SRI = {
  xterm: 'sha384-/nfmYPUzWMS6v2atn8hbljz7NE0EI1iGx34lJaNzyVjWGDzMv+ciUZUeJpKA3Glc',
  xtermCss: 'sha384-LJcOxlx9IMbNXDqJ2axpfEQKkAYbFjJfhXexLfiRJhjDU81mzgkiQq8rkV0j6dVh',
  fit: 'sha384-AQLWHRKAgdTxkolJcLOELg4E9rE89CPE2xMy3tIRFn08NcGKPTsELdvKomqji+DL',
  qrcode: 'sha384-8FWZA6BGMXhsfO+BLtrJK0We6gg5o1JyO8xQm6peWDEUs17ACA5ziE/NIAkl9z2k',
};

/* xterm.js loading on demand (local copy if unavailable: CDN) */
function loadScript(src, integrity) {
  return new Promise((res, rej) => {
    const s = document.createElement('script');
    if (integrity) { s.integrity = integrity; s.crossOrigin = 'anonymous'; }
    s.src = src; s.onload = res; s.onerror = () => { s.remove(); rej(new Error(src)); };
    document.head.appendChild(s);
  });
}
function loadCss(href, integrity) {
  const l = document.createElement('link');
  if (integrity) { l.integrity = integrity; l.crossOrigin = 'anonymous'; }
  l.rel = 'stylesheet'; l.href = href;
  document.head.appendChild(l);
}
let xtermPromise = null;
function loadXterm() {
  if (window.Terminal && window.FitAddon) return Promise.resolve();
  if (xtermPromise) return xtermPromise;
  xtermPromise = (async () => {
    const sets = [
      ['vendor/xterm.css', 'vendor/xterm.js', 'vendor/xterm-addon-fit.js', false],
      ['https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.css', 'https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.js',
        'https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js', true],
    ];
    for (const [css, js, fit, cdn] of sets) {
      try {
        await loadScript(js, cdn ? SRI.xterm : undefined);
        await loadScript(fit, cdn ? SRI.fit : undefined);
        loadCss(css, cdn ? SRI.xtermCss : undefined);
        return;
      } catch (e) { /* Next source */ }
    }
    xtermPromise = null;
    throw new Error('The terminal component (xterm.js) cannot be loaded.');
  })();
  return xtermPromise;
}
